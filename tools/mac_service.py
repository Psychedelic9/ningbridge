"""Install the signed EasyTier app's built-in core as a dedicated launchd job.

Run as the desktop user. Without --install this only checks the inputs.
The administrator prompt is handled by macOS. No secret goes in a plist or argv.
"""
import argparse
import hashlib
import ipaddress
import os
from pathlib import Path
import plistlib
import shlex
import socket
import subprocess
import sys
import tomllib

from check_mac import check, input_bytes, require

APP = Path('/Applications/easytier-gui.app')
EXECUTABLE = Path('Contents/MacOS/easytier-gui')
BASE = Path('/Library/Application Support/NingBridge')
LABEL = 'org.ningbridge.easytier'
PLIST = Path('/Library/LaunchDaemons') / (LABEL + '.plist')
REQUIREMENT = ('anchor apple generic and identifier "com.kkrainbow.easytier" '
               'and certificate leaf[subject.OU] = "M2G6355ZK7"')
PORTAL = '127.0.0.1:15888'


def launch_job():
    # EasyTier GUI 2.7.2 dispatches to easytier-core when passed arguments.
    return {
        'Label': LABEL,
        'ProgramArguments': [
            str(BASE / APP.name / EXECUTABLE), '-c', str(BASE / 'Mac.toml'),
            '--daemon', '--disable-env-parsing', '--no-tun', 'false',
            '--accept-dns', 'false', '--rpc-portal', PORTAL,
            '--rpc-portal-whitelist', '127.0.0.1/32',
            '--console-log-level', 'error',
        ],
        'WorkingDirectory': str(BASE),
        'EnvironmentVariables': {'HOME': '/var/root', 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin'},
        'RunAtLoad': True, 'KeepAlive': True, 'ThrottleInterval': 15,
        'Umask': 0o077, 'StandardOutPath': '/dev/null', 'StandardErrorPath': '/dev/null',
    }


def preflight(directory):
    require(sys.platform == 'darwin' and os.getuid() != 0, 'Use a desktop account')
    cfg, rd = check(directory)
    require(ipaddress.IPv4Address(rd['host']).is_global, 'Live server required')
    require(not os.path.lexists(BASE) and not os.path.lexists(PLIST), 'Existing installation')
    require(directory.stat().st_uid == os.getuid() and not directory.stat().st_mode & 0o077,
            'Private directory required')
    data = input_bytes(directory, 'Mac.toml')
    require(tomllib.loads(data.decode('utf-8-sig')) == cfg, 'Configuration changed')
    require(b'${' not in data, 'Literal configuration required')
    info = plistlib.loads((APP / 'Contents/Info.plist').read_bytes())
    require(not APP.is_symlink() and info['CFBundleShortVersionString'] == '2.7.2',
            'Check installed app')
    for args in (['/usr/bin/codesign', '--verify', '--deep', '--strict', '-R=' + REQUIREMENT, APP],
                 ['/usr/sbin/spctl', '--assess', '--type', 'execute', APP],
                 [APP / EXECUTABLE, '--disable-env-parsing', '-c', directory / 'Mac.toml',
                  '--check-config']):
        subprocess.run(args, check=True, capture_output=True, timeout=45)
    for name in ('easytier-core', 'easytier-gui'):
        require(subprocess.run(['/usr/bin/pgrep', '-ix', name], capture_output=True, timeout=5
                               ).returncode == 1, 'Another instance may be active')
    address = str(ipaddress.IPv4Interface(cfg['ipv4']).ip)
    local = subprocess.check_output(['/sbin/ifconfig', '-a'], text=True, timeout=5)
    require(address not in local.split(), 'Address in use')
    for host, port, sock_type in (('127.0.0.1', 15888, socket.SOCK_STREAM),
                                 ('0.0.0.0', 11010, socket.SOCK_STREAM),
                                 ('0.0.0.0', 11010, socket.SOCK_DGRAM)):
        with socket.socket(socket.AF_INET, sock_type) as s:
            s.bind((host, port))
    return hashlib.sha256(data).hexdigest()


def install_command(source, digest):
    # Only a fixed destination is created. Copy into root-owned storage and check
    # the actual copies again before anything is run by launchd.
    quote = shlex.quote
    job = plistlib.dumps(launch_job()).decode('ascii')
    return f"""set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
umask 077
base={quote(str(BASE))}
job={quote(str(PLIST))}
src={quote(str(source))}
app={quote(str(APP))}
test ! -e "$base" && test ! -L "$base" || exit 2
test ! -e "$job" && test ! -L "$job" || exit 2
if launchctl print system/{LABEL} >/dev/null 2>&1; then exit 2; fi
test -f "$src" && test ! -L "$src" || exit 3
test -d "$app" && test ! -L "$app" || exit 3
mkdir -m 700 "$base"
trap 'if test "$base/job.plist" -ef "$job"; then unlink "$job"; fi; /bin/rm -rf "$base"' EXIT
chown root:wheel "$base"
install -o root -g wheel -m 600 "$src" "$base/Mac.toml"
test "$(shasum -a 256 "$base/Mac.toml" | cut -d ' ' -f1)" = {quote(digest)}
ditto "$app" "$base/easytier-gui.app"
test -z "$(find "$base/easytier-gui.app" -type l -print -quit)"
chown -R root:wheel "$base/easytier-gui.app"
chmod -R go-w "$base/easytier-gui.app"
codesign --verify --deep --strict {quote('-R=' + REQUIREMENT)} "$base/easytier-gui.app"
spctl --assess --type execute "$base/easytier-gui.app"
test "$(plutil -extract CFBundleShortVersionString raw "$base/easytier-gui.app/Contents/Info.plist")" = 2.7.2
printf '%s' {quote(job)} > "$base/job.plist"
plutil -lint "$base/job.plist" >/dev/null
chmod 644 "$base/job.plist"
chown root:wheel "$base/job.plist"
ln "$base/job.plist" "$job"
launchctl bootstrap system "$job"
trap - EXIT
"""


def authorize(script, prompt='NingBridge: install the signed EasyTier core and its private launchd configuration.'):
    # Pass the script through stdin. Escape it for an AppleScript string literal,
    # keeping quoted shell paths (including spaces and non-ASCII) intact.
    escaped = script.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
    source = f'do shell script "{escaped}" with prompt "{prompt}" with administrator privileges'
    return subprocess.run(['/usr/bin/osascript', '-'], input=source, capture_output=True,
                          text=True, timeout=300, check=True).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Private pairing folder outside this checkout')
    parser.add_argument('--install', action='store_true', help='Show the macOS administrator prompt')
    args = parser.parse_args()
    try:
        directory = args.directory.expanduser().resolve(strict=True)
        digest = preflight(directory)
        print('PASS signed app, profile, address and local ports', flush=True)
        if args.install:
            authorize(install_command(directory / 'Mac.toml', digest))
            print('PASS registered EasyTier job. Verify routes and peer status separately.')
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError,
            subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
        print(f'FAIL ({type(exc).__name__}): check local inputs, conflicts and administrator consent.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
