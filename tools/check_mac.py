"""Check a privately transferred Mac pairing folder without connecting to any host.

Python 3.11+. This tool never writes the pairing material or emits its values.
It checks consistency, not the provenance or trustworthiness of the input.
"""

import argparse
import base64
import ipaddress
import json
import os
from pathlib import Path
import stat
import sys
import tomllib

from cache_clients import select_packages, verified


def require(ok, message):
    if not ok:
        raise ValueError(message)


def input_bytes(directory, filename):
    path = directory / filename
    require(path.is_file() and not path.is_symlink(),
            'Missing, oversized or linked pairing input')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_size <= 65536, 'Invalid input')
        data = stream.read(65537)
    require(len(data) <= 65536, 'Oversized input')
    return data


def unique_fields(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), 'Duplicate import fields')
    return result


def validate_pair(config, import_text):
    identity = config['network_identity']
    secret = identity['network_secret']
    require(isinstance(secret, str) and len(secret) >= 40 and '<' not in secret,
            'Check the private network secret')
    require(set(identity) == {'network_name', 'network_secret'} and
            all(isinstance(s, str) and s.strip() for s in (identity['network_name'], config['hostname'])),
            'Check profile identity')
    iface = ipaddress.IPv4Interface(config['ipv4'])
    require(iface.network.prefixlen == 24 and any(iface.network.subnet_of(ipaddress.ip_network(net))
            for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
            and iface.ip not in (iface.network.network_address, iface.network.broadcast_address),
            'Expected a usable private /24 interface address')
    flags = config['flags']
    require(all(flags.get(k) is True for k in ('enable_encryption', 'p2p_only', 'disable_relay_data',
            'private_mode', 'disable_upnp')) and flags.get('enable_exit_node') is False,
            'Check encryption, P2P and relay settings')
    require(set(config['secure_mode']) == {'enabled'} and config['secure_mode']['enabled'] is True,
            'Expected secure mode without the discovery server private key')
    allowed = {'flags', 'hostname', 'ipv4', 'listeners', 'network_identity', 'peer', 'secure_mode'}
    require(set(config) <= allowed and set(flags) <= {
        'enable_encryption', 'p2p_only', 'disable_relay_data', 'private_mode',
        'disable_upnp', 'enable_exit_node', 'lazy_p2p'}, 'Review unexpected overlay settings')
    require(flags.get('lazy_p2p', False) is False, 'Expected proactive P2P')
    listeners = config.get('listeners', [])
    require(isinstance(listeners, list) and len(listeners) == len(set(listeners)) and
            set(listeners) <= {'tcp://0.0.0.0:11010', 'udp://0.0.0.0:11010'},
            'Review unexpected listeners')
    encoded = import_text.strip()[::-1]
    rd = json.loads(base64.b64decode(encoded, altchars=b'-_', validate=True),
                    object_pairs_hook=unique_fields)
    require(isinstance(rd, dict) and set(rd) == {'host', 'relay', 'api', 'key'}
            and all(isinstance(s, str) for s in rd.values())
            and rd['host'] == rd['relay'] and rd['host'] and rd['api'] == '',
            'Review ID and relay settings')
    server = ipaddress.IPv4Address(rd['host'])
    require(not (server.is_unspecified or server.is_multicast or server.is_loopback
                 or server.is_link_local or server in iface.network), 'Check server address')
    require(len(base64.b64decode(rd['key'], validate=True)) == 32, 'Invalid RustDesk server key')
    peers = config['peer']
    expected = {f"{proto}://{rd['host']}:11010" for proto in ('tcp', 'udp')}
    require(isinstance(peers, list) and len(peers) == 2
            and all(set(p) == {'uri', 'peer_public_key'} for p in peers)
            and {p['uri'] for p in peers} == expected,
            'EasyTier and RustDesk endpoints differ')
    keys = {p['peer_public_key'] for p in peers}
    require(len(keys) == 1 and len(base64.b64decode(keys.pop(), validate=True)) == 32,
            'Check discovery key pinning')
    return rd


def check(directory, chip=None):
    directory = directory.expanduser().resolve(strict=True)
    require(directory.is_dir() and not directory.is_relative_to(Path(__file__).resolve().parents[1]),
            'Keep the Mac handoff outside the checkout')
    cfg = tomllib.loads(input_bytes(directory, 'Mac.toml').decode('utf-8-sig'))
    rd = validate_pair(cfg, input_bytes(directory, 'RustDesk导入.txt').decode('utf-8-sig'))
    if chip:
        packages = select_packages(chip)
        require(len(packages) == 2, 'Expected two installers')
        for _, _, name, size, expected in packages:
            require(verified(directory / name, expected, size), 'Missing installer for selected chip')
    return cfg, rd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Private folder outside the Git checkout')
    parser.add_argument('--chip', choices=['apple-silicon', 'intel'],
                        help='Also verify the two DMGs in this folder')
    args = parser.parse_args()
    try:
        check(args.directory, args.chip)
    except (OSError, TypeError, ValueError, KeyError, RecursionError, AttributeError) as err:
        # Decoder and OS exceptions can reveal paths, tokens or excerpts of invalid input.
        print(f'FAIL ({type(err).__name__}): check private inputs and selected chip locally.',
              file=sys.stderr)
        return 1
    print('PASS Mac pairing checks' + (' and both DMG checksums' if args.chip else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
