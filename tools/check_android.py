"""USB checks for the paired Android. No passwords or screenshots.

Run from the Mac. Default mode makes no remote connection. Optional --probe
checks a greeting after verifying APKs and the VPN route. --open also requests
a new direct session in the official Android app. Saved credentials may apply.
"""
import argparse
import ipaddress
from pathlib import Path
import re
import subprocess
import sys
import time

from cache_clients import select_packages
from check_mac import check, require
from desktop_probe import addresses, is_greeting, PORT

ET = 'com.kkrainbow.easytier'
RD = 'com.carriez.flutter_hbb'


class TunnelUnavailable(ValueError):
    """No usable EasyTier network record for this phone."""


def vpn_hint(adb):
    """Distinguish a stopped package from an unconfirmed tunnel. Do not start it."""
    try:
        user = adb('am', 'get-current-user').decode('ascii').strip()
        data = adb('dumpsys', 'package', ET).decode(errors='replace')
        if user.isdecimal() and re.search(r'^\s*User ' + user + r':[^\n]*\bstopped=true\b', data, re.M):
            return 'Android reports EasyTier stopped. Scroll to the bottom of the saved profile to run it.'
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return 'Verify the saved network is running, Android VPN permission is granted and the route matches.'


def vpn_link(text, android):
    network = ipaddress.IPv4Network(android + '/24', strict=False)
    records = [line for line in text.splitlines() if 'NetworkAgentInfo' in line
               and 'InterfaceName: tun' in line and re.search(r'\bVPN\b', line)
               and not re.search(r'\b(?:DISCONNECTED|DISCONNECTING|CONNECTING|SUSPENDED)\b', line)
               and re.search(r'(?<![\w.])' + re.escape(ET) + r'(?![\w.])', line)]
    require(len(records) == 1, 'Expected one live EasyTier VPN')
    line = records[0]
    links = re.search(r'LinkAddresses:\s*\[([^\]]+)\]', line)
    require(links and re.search(r'(?<![\d.])' + re.escape(android) + r'/24\b', links[1]),
            'Address mismatch')
    routes = line.partition('Routes:')[2]
    require(re.search(r'(?<![\d.])' + re.escape(str(network)) + r'\b', routes), 'Route mismatch')
    transports = re.search(r'Transports:\s*([A-Z&|_]+)', line)
    if transports:
        flags = set(re.split(r'[&|]', transports[1]))
        paths = flags & {'WIFI', 'CELLULAR'}
        if 'VPN' in flags and len(paths) == 1:
            return paths.pop()
    return 'unknown'


def apk_match(adb, package, expected):
    path = adb('pm', 'path', package).decode('ascii').strip().removeprefix('package:')
    require(re.fullmatch(r'/data/app/[~A-Za-z0-9_+=./-]+/base\.apk', path)
            and '..' not in path, 'Expected single APK')
    actual = adb('sha256sum', path).split(maxsplit=1)
    return bool(actual) and actual[0] == expected.encode('ascii')


def link(adb, peers):
    text = adb('dumpsys', 'connectivity').decode(errors='replace')
    try:
        return vpn_link(text, peers['Android'])
    except ValueError:
        raise TunnelUnavailable from None


def wait_for_greeting(adb, peers, target, wait, expected=None):
    """Never send a probe while the pinned VPN is absent or switching bearers."""
    deadline = time.monotonic() + wait
    attempts = 0
    while True:
        try:
            bearer = link(adb, peers)
        except ValueError:
            bearer = None
        if bearer in ('WIFI', 'CELLULAR') and (not expected or bearer == expected):
            attempts += 1
            reply = adb('toybox', 'nc', '-w', '4', '-W', '2', peers[target], str(PORT))
            if is_greeting(reply):
                try:
                    if link(adb, peers) == bearer:
                        return bearer
                except ValueError:
                    pass
        remaining = deadline - time.monotonic()
        if remaining <= 0 or attempts >= 5:
            if bearer is None:
                raise TunnelUnavailable
            if bearer == 'unknown':
                print('CHECK Android has one active VPN transport, Wi-Fi or cellular.')
            elif expected and bearer != expected:
                print('CHECK Android is on the expected transport.')
            else:
                print('CHECK target P2P and listener. Use your self-hosted ID if necessary.')
            raise ValueError('Not ready')
        time.sleep(min(max(2, wait / 5) if attempts else 2, remaining))


def open_session(adb, address, files=False):
    kind = 'file-transfer' if files else 'connect'
    host = ipaddress.IPv4Address(address)
    uri = f'rustdesk://{kind}/{host}:{PORT}'
    args = ['-a', 'android.intent.action.VIEW', '-d', uri, '-p', RD]
    activity = adb('cmd', 'package', 'resolve-activity', '--brief', *args)
    require(any(line.startswith(RD.encode() + b'/') for line in activity.splitlines()),
            'No handler for the requested action')
    result = adb('am', 'start', *args)
    require(b'Starting:' in result and b'Error' not in result, 'App launch failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Mac pairing folder outside the checkout')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--probe', choices=('Windows', 'Mac'), help='One pre-login handshake by default')
    action.add_argument('--open', choices=('Windows', 'Mac'), help='Open a direct session after a greeting')
    parser.add_argument('--files', action='store_true', help='Open a file transfer instead of desktop')
    parser.add_argument('--wait', type=int, default=0, metavar='SECONDS',
                        help='Wait after network change (0–60 seconds, at most five handshakes)')
    parser.add_argument('--transport', choices=['cellular', 'wifi'], help='Require the expected VPN transport')
    parser.add_argument('--adb', default='adb', help='Path to Android SDK platform-tools adb')
    args = parser.parse_args()
    if not 0 <= args.wait <= 60 or (args.wait and not (args.probe or args.open)):
        parser.error('--wait needs a target and must be within 0–60')
    if args.files and not args.open:
        parser.error('--files requires --open')

    def adb(*parts):
        return subprocess.run([args.adb, '-d', 'exec-out', *parts], check=True, timeout=15,
                              capture_output=True).stdout

    try:
        cfg, _ = check(args.directory)
        peers = addresses(cfg)
        for package, record in zip((ET, RD), select_packages('android'), strict=True):
            require(apk_match(adb, package, record[4]), 'APK digest mismatch')
            print('PASS', 'EasyTier' if package == ET else 'RustDesk', 'APK SHA-256')
        target = args.probe or args.open
        expected = args.transport.upper() if args.transport else None
        if target:
            bearer = wait_for_greeting(adb, peers, target, args.wait, expected)
            print('PASS Android ->', target, 'RustDesk greeting (no login)')
        else:
            bearer = link(adb, peers)
            require(not expected or expected == bearer, 'Transport mismatch')
        print('PASS EasyTier VPN, address and route. Reported transport:', bearer)
        if args.open:
            open_session(adb, peers[target], args.files)
            print('Requested a direct RustDesk session. Confirm the remote screen or files in the app.')
        return 0
    except TunnelUnavailable:
        print('CHECK', vpn_hint(adb), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError,
            subprocess.SubprocessError) as exc:
        print(f'FAIL ({type(exc).__name__}): check USB permission, APKs, VPN and peer status.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
