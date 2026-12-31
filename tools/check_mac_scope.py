"""Compare the paired Android phone's EasyTier and Wi-Fi paths to Mac TCP 21118.

Use baseline before adding the PF guard and filtered afterwards, with RustDesk
direct IP OFF for both. The temporary listener only sends a random test nonce.
The live test checks RustDesk itself, after enabling direct IP.
"""
import argparse
import ipaddress
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading

from cache_clients import select_packages
from check_android import ET, apk_match, vpn_link
from check_mac import check, require
from desktop_probe import addresses, is_greeting, PORT
from mac_guard import installed
from mac_status import interface, output, tunnel_matches


def test_listener(address, expected, connect):
    nonce = secrets.token_bytes(24)
    seen = []
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((address, PORT))
        listener.listen(1)
        listener.settimeout(5)

        def answer():
            try:
                client, origin = listener.accept()
                with client:
                    seen.append(origin[0])
                    if origin[0] in expected:
                        client.sendall(nonce)
            except OSError:
                pass

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        result = connect(address)
        thread.join(5.5)
        require(not thread.is_alive(), 'Listener timeout')
        if seen:
            require(result == nonce, 'Unexpected inbound connection')
        return bool(seen)


def wifi_peers(text, lan):
    value = ipaddress.IPv4Address(lan)
    require(value.is_private and not value.is_loopback, 'Use private Wi-Fi')
    subnet = ipaddress.IPv4Network(lan + '/24', strict=False)
    matches = set()
    for line in text.splitlines():
        if ('NetworkAgentInfo' not in line or not re.search(r'Transports:\s*WIFI\s', line)
                or 'InterfaceName: wlan' not in line):
            continue
        links = re.search(r'LinkAddresses:\s*\[([^\]]+)\]', line)
        if not links:
            continue
        for addr in re.findall(r'(?<![.0-9])(\d{1,3}(?:\.\d{1,3}){3})/24\b', links[1]):
            ip = ipaddress.IPv4Address(addr)
            if ip in subnet and ip not in (value, subnet.network_address, subnet.broadcast_address):
                matches.add(addr)
    require(len(matches) == 1, 'Check phone and Mac on the same Wi-Fi /24')
    return matches


def check_scope(args):
    require(sys.platform == 'darwin', 'Use macOS')
    config, rd = check(args.directory)
    peers = addresses(config)

    def adb(*parts):
        return subprocess.run([args.adb, '-d', 'exec-out', *parts], check=True, timeout=15,
                              capture_output=True).stdout

    def connect(target):
        return adb('toybox', 'nc', '-w', '3', '-W', '2', target, str(PORT))

    require(apk_match(adb, ET, select_packages('android')[0][4]), 'Unexpected Android client')
    text = adb('dumpsys', 'connectivity').decode(errors='replace')
    require(vpn_link(text, peers['Android']) == 'WIFI' and
            tunnel_matches(peers['Android'], peers['Mac']), 'Check active tunnel and Wi-Fi')
    nic = interface(rd['host'])
    require(re.fullmatch(r'en[0-9]+', nic), 'Check physical interface')
    lan = output('/usr/sbin/ipconfig', 'getifaddr', nic).strip()
    phone = wifi_peers(text, lan)
    require(installed() == (args.mode != 'baseline'), 'Wrong test phase')
    if args.mode == 'live':
        require(is_greeting(connect(peers['Mac'])), 'Expected RustDesk through EasyTier')
        require(not is_greeting(connect(lan)), 'Unexpected LAN greeting')
        require(is_greeting(connect(peers['Mac'])), 'Retest after a phone disconnection')
        print('PASS RustDesk greeting via EasyTier only. LAN returned no greeting.')
    else:
        require(test_listener(peers['Mac'], {peers['Android']}, connect), 'Overlay unavailable')
        reached = test_listener(lan, phone, connect)
        require(reached == (args.mode == 'baseline'), 'Unexpected Wi-Fi result')
        require(test_listener(peers['Mac'], {peers['Android']}, connect), 'Retest phone connectivity')
        print('PASS temporary nonce over EasyTier. Wi-Fi TCP accepted:', reached)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('mode', choices=['baseline', 'filtered', 'live'])
    parser.add_argument('--adb', default='adb')
    try:
        check_scope(parser.parse_args())
        return 0
    except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError,
            subprocess.SubprocessError) as exc:
        print(f'FAIL ({type(exc).__name__}): check phone, port and guard. Keep direct IP off.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
