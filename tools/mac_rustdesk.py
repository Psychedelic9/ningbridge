"""Prepare or audit a new macOS RustDesk profile without touching other profiles.

Uses only the Mac handoff and never accepts a password on the command line.
Invoke as the desktop user, before the first launch. The default is read-only.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import tomllib

from check_mac import check, input_bytes, require
from desktop_probe import addresses, PORT

APP = Path('/Applications/RustDesk.app')
PREFS = Path.home() / 'Library/Preferences/com.carriez.RustDesk'
PROFILE = 'RustDesk2.toml'
SERVER = 'Self-hosted ID, relay, key and empty API'
CONNECTION = 'No RustDesk proxy, WebSocket or forced relay'
AUTH = 'Permanent password only (policy)'
ACCESS = 'Keyboard, clipboard, files and auxiliary restrictions'
PRIVATE = 'Private preferences'
DIRECT_OFF = 'Direct IP disabled until filtered'
DIRECT_PORT = 'Direct IP off or configured for TCP 21118'
DEFAULTS = {
    'access-mode': 'custom',
    'approve-mode': 'password',
    'verification-method': 'use-permanent-password',
    'enable-keyboard': 'Y',
    'enable-clipboard': 'Y',
    'enable-file-transfer': 'Y',
    'enable-audio': 'N',
    'enable-camera': 'N',
    'enable-lan-discovery': 'N',
    'enable-terminal': 'N',
    'enable-tunnel': 'N',
    'enable-remote-printer': 'N',
    'enable-remote-restart': 'N',
    'allow-remote-config-modification': 'N',
    'allow-remote-cm-modification': 'N',
    'allow-websocket': 'N',
    'force-always-relay': 'N',
    'direct-server': 'N',
    'direct-access-port': '21118',
}


def options(rd):
    return {**DEFAULTS, 'custom-rendezvous-server': rd['host'], 'relay-server': rd['relay'],
            'key': rd['key'], 'api-server': ''}


def profile_bytes(rd):
    # JSON quoting is compatible with these validated ASCII TOML strings.
    lines = ['[options]'] + [f'{key} = {json.dumps(value)}' for key, value in options(rd).items()]
    return ('\n'.join(lines) + '\n').encode('ascii')


def new_profile(folder, rd):
    """Publish a complete file atomically and exclusively, even if an app starts."""
    require(not folder.is_symlink(), 'Linked preferences')
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.stat()
    require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
            'A private preferences directory is required')
    require(not any(folder.glob('*.toml')), 'Existing profile')
    with tempfile.NamedTemporaryFile(dir=folder) as tmp:
        tmp.write(profile_bytes(rd))
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, folder / PROFILE)


def audit(folder, rd):
    require(not folder.is_symlink(), 'Linked preferences')
    raw = tomllib.loads(input_bytes(folder, PROFILE).decode('utf-8'))
    current = raw['options']
    expected = options(rd)
    remote = ('custom-rendezvous-server', 'relay-server', 'key', 'api-server')
    compatible = all(current.get(k, '') == expected[k] for k in remote)
    plain = 'socks' not in raw and not current.get('proxy-url') and all(
        current.get(k, '') in ('N', '') for k in ('force-always-relay', 'allow-websocket'))
    auth = all(current.get(k) == expected[k] for k in ('approve-mode', 'verification-method'))
    access = all(current.get(k) == v for k, v in DEFAULTS.items()
                 if k.startswith(('enable-', 'allow-remote-'))) and current.get('access-mode') == 'custom'
    private = (folder.stat().st_uid == os.getuid() and not folder.stat().st_mode & 0o077
               and (folder / PROFILE).stat().st_uid == os.getuid()
               and not stat.S_IMODE((folder / PROFILE).stat().st_mode) & 0o077)
    disabled = current.get('direct-server', '') in ('N', '')
    return {
        SERVER: compatible,
        CONNECTION: plain,
        AUTH: auth,
        ACCESS: access,
        PRIVATE: private,
        DIRECT_OFF: disabled,
        DIRECT_PORT: disabled or (current.get('direct-server') == 'Y'
                                  and current.get('direct-access-port') == str(PORT)),
    }


def write_note(directory, cfg, state):
    """Opt-in, owner-only local handoff. Never write a password."""
    require(state[SERVER] and state[CONNECTION] and state[PRIVATE], 'Check client configuration')
    require(directory.stat().st_uid == os.getuid() and not directory.stat().st_mode & 0o077,
            'Private folder required')
    identity = tomllib.loads(input_bytes(PREFS, 'RustDesk.toml').decode('utf-8'))
    require(identity.get('key_confirmed') is True, 'ID registration pending')
    result = subprocess.run([APP / 'Contents/MacOS/RustDesk', '--get-id'],
                            capture_output=True, check=True, timeout=15)
    machine = result.stdout.decode('ascii').strip()
    require(re.fullmatch(r'[0-9]{6,12}', machine), 'Unexpected ID format')
    peers = addresses(cfg)
    dest = directory / 'Mac连接信息.txt'
    with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                   'w', encoding='utf-8') as f:
        f.write('宁桥 · 仅限本人查看，请勿上传。\n')
        f.write(f"从 Windows 或安卓连接 Mac，受限直连入口 {peers['Mac']}:{PORT}\n")
        f.write(f'自建 RustDesk 备用 ID {machine}\n')
        f.write(f"从 Mac 连接 Windows，专网入口 {peers['Windows']}:{PORT}\n")
        f.write('先确认 P2P。只在自己的 RustDesk 窗口输入被控端的独立密码。\n')


def verify_bundle():
    info = plistlib.loads((APP / 'Contents/Info.plist').read_bytes())
    require(info['CFBundleShortVersionString'] == '1.5.5', 'Unexpected version')
    requirement = 'anchor apple generic and identifier "com.carriez.rustdesk" and certificate leaf[subject.OU] = "HZF9JMC8YN"'
    for args in (['/usr/bin/codesign', '--verify', '--strict', '--deep', '-R=' + requirement, APP],
                 ['/usr/sbin/spctl', '--assess', '--type', 'execute', APP]):
        subprocess.run(args, check=True, timeout=45, capture_output=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Private pairing folder outside this repository')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--initialize', action='store_true', help='Only before first start. Never overwrites.')
    action.add_argument('--note', action='store_true',
                        help='After registration, create an owner-only connection note beside Mac.toml')
    args = parser.parse_args()
    try:
        require(sys.platform == 'darwin' and os.getuid() != 0, 'Run as the macOS desktop user')
        directory = args.directory.expanduser().resolve(strict=True)
        cfg, rd = check(directory)
        verify_bundle()
        if args.initialize:
            server = ipaddress.IPv4Address(rd['host'])
            require(server.is_global and not server.is_reserved, 'A real server is required')
            require(subprocess.run(['/usr/bin/pgrep', '-ix', 'RustDesk'],
                                   capture_output=True, timeout=5).returncode == 1, 'Check running client')
            new_profile(PREFS, rd)
        result = audit(PREFS, rd)
        if args.note:
            write_note(directory, cfg, result)
            print('PASS private connection note created')
        if not result.pop(DIRECT_OFF):
            print('Direct IP enabled. Verify the allowed and denied paths with check_mac_scope.py.')
        for item, ok in result.items():
            print('PASS' if ok else 'CHECK', item)
        return int(not all(result.values()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError,
            subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
        print(f'FAIL ({type(exc).__name__}): check app, private inputs and existing profile locally.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
