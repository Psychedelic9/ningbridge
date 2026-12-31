"""Install a separate deny-only PF anchor for Mac direct TCP access.

This never enables a RustDesk listener. Test permitted and denied paths before
enabling direct IP. No default firewall rules or server files are replaced.
"""
import argparse
import hashlib
import ipaddress
import os
from pathlib import Path
import plistlib
import shlex
import subprocess
import sys
import tempfile
import time

from check_mac import check, require
from desktop_probe import addresses, PORT
from mac_service import authorize, BASE, LABEL
from mac_status import service_running, tunnel_matches

GUARD = 'org.ningbridge.direct'
ANCHOR = 'com.apple/' + GUARD
JOB = Path('/Library/LaunchDaemons') / (GUARD + '.plist')
READY = Path('/var/run') / (GUARD + '.ready')
SCRIPT = Path(__file__).with_suffix('.sh')


def rules(config):
    peers = addresses(config)
    mac, windows, android = [ipaddress.IPv4Address(peers[k]) for k in ('Mac', 'Windows', 'Android')]
    # No pass rule: the rest of the system policy still applies. Reverse-path
    # filtering also rejects a spoofed trusted source arriving via a LAN NIC.
    return (f'table <nbtrusted> const {{ {windows}, {android} }}\n'
            f'block drop in quick inet6 proto tcp from any to any port = {PORT}\n'
            f'block drop in quick inet proto tcp from any to ! {mac} port = {PORT}\n'
            f'block drop in quick inet proto tcp from ! <nbtrusted> to {mac} port = {PORT}\n'
            f'block drop in quick inet proto tcp from urpf-failed to {mac} port = {PORT}\n').encode('ascii')


def job():
    return {'Label': GUARD, 'ProgramArguments': ['/bin/sh', str(BASE / 'direct.sh')],
            'RunAtLoad': True, 'KeepAlive': {'SuccessfulExit': False}, 'ThrottleInterval': 20,
            'StandardOutPath': '/dev/null', 'StandardErrorPath': '/dev/null', 'Umask': 0o077}


def stage(directory, config):
    require(not SCRIPT.is_symlink(), 'Unexpected guard script')
    # Keep the launchd entry out of the public job directory until the root-owned
    # copies match every planned digest and the first anchor load has succeeded.
    job_copy = BASE / 'direct.plist'
    plans = [('direct.pf', rules(config), BASE / 'direct.pf', '600'),
             ('direct.sh', SCRIPT.read_bytes(), BASE / 'direct.sh', '600'),
             ('direct.plist', plistlib.dumps(job()), job_copy, '644')]
    quote = shlex.quote
    checks = []
    copies = []
    for name, data, target, mode in plans:
        local = directory / name
        with local.open('xb') as f:
            f.write(data)
        expected = hashlib.sha256(data).hexdigest()
        dest = quote(str(target))
        checks.append(f'test ! -e {dest} && test ! -L {dest} || exit 2')
        copies += [f'install -o root -g wheel -m {mode} {quote(str(local))} {dest}',
                   f'test "$(shasum -a 256 {dest} | cut -d " " -f1)" = {expected}']
    return '\n'.join(['set -eu', 'umask 077', 'PATH=/usr/bin:/bin:/usr/sbin:/sbin',
                      f'base={quote(str(BASE))}', 'test ! -L "$base"',
                      'test "$(stat -f %u:%Lp "$base")" = 0:700',
                      f'launchctl print system/{LABEL} >/dev/null',
                      f'if launchctl print system/{GUARD} >/dev/null 2>&1; then exit 2; fi',
                      'pfctl -sr 2>/dev/null | grep -Fq \'anchor "com.apple/*"\'',
                      f'test -z "$(pfctl -a {ANCHOR} -sr 2>/dev/null)"',
                      f'test ! -e {JOB} && test ! -L {JOB} || exit 2',
                      *checks, *copies, f'plutil -lint {quote(str(job_copy))} >/dev/null',
                      '/bin/sh "$base/direct.sh"', f'ln {quote(str(job_copy))} {JOB}',
                      f'launchctl bootstrap system {JOB}'])


def installed():
    return (not READY.is_symlink() and READY.is_file() and READY.stat().st_uid == 0
            and not READY.stat().st_mode & 0o022 and READY.read_bytes() == b'ok\n'
            and JOB.is_file() and not JOB.is_symlink() and JOB.stat().st_uid == 0
            and not JOB.stat().st_mode & 0o022
            and plistlib.loads(JOB.read_bytes()) == job())


def verify_active(config):
    """Inspect the active kernel rules. Keep raw output in memory and off screen."""
    command = f"""set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
pfctl -s info 2>/dev/null | grep -q '^Status: Enabled'
pfctl -sr 2>/dev/null | grep -Fq 'anchor "com.apple/*"'
pfctl -a {ANCHOR} -sr 2>/dev/null
echo ---trusted---
pfctl -a {ANCHOR} -t nbtrusted -T show 2>/dev/null
"""
    result = authorize(command, 'NingBridge: read the active PF rules and trusted peers for TCP 21118.')
    active, separator, trusted = result.partition('---trusted---')
    expected = rules(config).decode('ascii').splitlines()[1:]
    # macOS may reorder these four deny-only rules when loading the anchor.
    # Keep duplicates significant and reject any additional rule, including pass.
    actual = sorted(line.split() for line in active.splitlines() if line.strip())
    require(separator and actual == sorted(line.split() for line in expected),
            'Unexpected active PF rules')
    peers = addresses(config)
    require(sorted(trusted.split()) == sorted([peers['Windows'], peers['Android']]),
            'Unexpected PF source table')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--install', action='store_true', help='Ask macOS to install the isolated anchor')
    action.add_argument('--verify-active', action='store_true',
                        help='Ask macOS to read the active PF anchor and source table without reloading')
    args = parser.parse_args()
    try:
        require(sys.platform == 'darwin' and os.getuid() != 0, 'Run as desktop user')
        cfg, _ = check(args.directory)
        peers = addresses(cfg)
        subprocess.run(['/sbin/pfctl', '-q', '-n', '-a', ANCHOR, '-f', '-'],
                       input=rules(cfg), capture_output=True, timeout=10, check=True)
        print('PASS direct filter syntax')
        if args.install:
            require(not os.path.lexists(JOB) and not os.path.lexists(READY), 'Existing filter')
            require(service_running('system/' + LABEL) and all(
                tunnel_matches(peers[name], peers['Mac']) for name in ('Windows', 'Android')),
                'Expected the Mac tunnel')
            with tempfile.TemporaryDirectory() as temp:
                command = stage(Path(temp), cfg)
                authorize(command, 'NingBridge: restrict inbound TCP 21118 to two private peers with PF.')
            for _ in range(12):
                if installed():
                    break
                time.sleep(0.5)
            require(installed(), 'Check the guard locally')
            print('PASS installed. Confirm allowed and denied paths before enabling RustDesk direct IP.')
        elif args.verify_active:
            verify_active(cfg)
            print('PASS PF enabled, wildcard anchor present, active TCP rules and trusted sources match.')
            print('Test both paths separately to confirm reachability.')
        else:
            print('Launch job and last successful load marker:', installed())
        return 0
    except subprocess.TimeoutExpired:
        print('CHECK timed out. Confirm the administrator prompt and verify PF before using direct IP.',
              file=sys.stderr)
        return 1
    except (OSError, TypeError, KeyError, AttributeError, ValueError, RecursionError,
            subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
        print(f'FAIL ({type(exc).__name__}): keep direct IP disabled and check the local filter.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
