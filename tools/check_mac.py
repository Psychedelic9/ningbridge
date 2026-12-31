"""Check a privately transferred Mac pairing folder without connecting to any host.

Python 3.11+. This tool never writes the pairing material or emits its values.
It checks consistency, not the provenance or trustworthiness of the input.
"""

import argparse
import base64
import ipaddress
import json
from pathlib import Path
import sys
import tomllib

from cache_clients import select_packages, verified


def require(ok, message):
    if not ok:
        raise ValueError(message)


def input_bytes(directory, filename):
    path = directory / filename
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 65536,
            'Missing, oversized or linked pairing input')
    return path.read_bytes()


def validate_pair(config, import_text):
    identity = config['network_identity']
    secret = identity['network_secret']
    require(isinstance(secret, str) and len(secret) >= 40 and '<' not in secret,
            'Check the private network secret')
    require(identity['network_name'] and config['hostname'], 'Missing profile name')
    iface = ipaddress.IPv4Interface(config['ipv4'])
    require(iface.network.prefixlen == 24 and any(iface.network.subnet_of(ipaddress.ip_network(net))
            for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
            and iface.ip not in (iface.network.network_address, iface.network.broadcast_address),
            'Expected a usable private /24 interface address')
    flags = config['flags']
    require(all(flags.get(k) is True for k in ('enable_encryption', 'p2p_only', 'disable_relay_data',
            'private_mode', 'disable_upnp')) and flags.get('enable_exit_node') is False,
            'Check encryption, P2P and relay settings')
    require(config['secure_mode']['enabled'] is True and
            not config['secure_mode'].get('local_private_key'),
            'Expected secure mode without the discovery server private key')
    allowed = {'flags', 'hostname', 'ipv4', 'listeners', 'network_identity', 'peer', 'secure_mode'}
    require(set(config) <= allowed and set(flags) <= {
        'enable_encryption', 'p2p_only', 'disable_relay_data', 'private_mode',
        'disable_upnp', 'enable_exit_node', 'lazy_p2p'}, 'Review unexpected overlay settings')
    encoded = import_text.strip()[::-1]
    rd = json.loads(base64.b64decode(encoded, altchars=b'-_', validate=True))
    require(set(rd) == {'host', 'relay', 'api', 'key'} and rd['host'] == rd['relay']
            and rd['host'] and not rd['api'], 'Review ID and relay settings')
    require(len(base64.b64decode(rd['key'], validate=True)) == 32, 'Invalid RustDesk server key')
    peers = config['peer']
    expected = {f"{proto}://{rd['host']}:11010" for proto in ('tcp', 'udp')}
    require(len(peers) == 2 and {p['uri'] for p in peers} == expected,
            'EasyTier and RustDesk endpoints differ')
    keys = {p['peer_public_key'] for p in peers}
    require(len(keys) == 1 and len(base64.b64decode(keys.pop(), validate=True)) == 32,
            'Check discovery key pinning')


def check(directory, chip=None):
    directory = directory.expanduser().resolve(strict=True)
    require(directory.is_dir() and not directory.is_relative_to(Path(__file__).resolve().parents[1]),
            'Keep the Mac handoff outside the checkout')
    cfg = tomllib.loads(input_bytes(directory, 'Mac.toml').decode('utf-8-sig'))
    validate_pair(cfg, input_bytes(directory, 'RustDesk导入.txt').decode('utf-8-sig'))
    if chip:
        packages = select_packages(chip)
        require(len(packages) == 2, 'Expected two installers')
        for _, _, name, size, expected in packages:
            require(verified(directory / name, expected, size), 'Missing installer for selected chip')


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
