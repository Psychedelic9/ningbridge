"""Redacted live EasyTier and RustDesk checks for macOS. No server administration.

--desktop / --files open a local RustDesk window only after checking the direct
path. Authentication stays in RustDesk. Never print the raw process outputs.
"""
import argparse
import contextlib
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from urllib.parse import urlsplit
import zipfile

from cache_clients import mac_cli, out
from check_mac import check, input_bytes, require
from desktop_probe import addresses, greeting_ms, PORT
import mac_rustdesk as rd
from mac_service import LABEL, PORTAL
from verify_rustdesk import check_coordination, check_relay


def output(*args, optional=False):
    result = subprocess.run(args, timeout=10, capture_output=True)
    require(not result.returncode or optional, 'Local command unavailable')
    return result.stdout.decode('utf-8', errors='replace')


@contextlib.contextmanager
def status_client():
    """Only run the status CLI, as the signed-in user, from the pinned archive."""
    chip = {'arm64': 'apple-silicon', 'x86_64': 'intel'}[platform.machine()]
    _, folder, name, size, digest = mac_cli[chip]
    archive = out / folder / name
    require(not archive.is_symlink() and archive.is_file() and archive.stat().st_size == size,
            'Check the CLI archive')
    with archive.open('rb') as f:
        data = f.read(size + 1)
    require(len(data) == size and hashlib.sha256(data).hexdigest() == digest, 'Archive mismatch')
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(io.BytesIO(data)) as source:
        exe = Path(tmp) / 'easytier-cli'
        member = name.removesuffix('-v2.7.2.zip') + '/easytier-cli'
        with exe.open('xb') as f:
            f.write(source.read(member))
        exe.chmod(0o700)
        yield exe


def interface(address):
    ip = ipaddress.ip_address(address)
    family = '-inet6' if ip.version == 6 else '-inet'
    raw = output('/sbin/route', '-n', 'get', family, str(ip), optional=True)
    match = re.search(r'interface:\s+(\w+)', raw)
    return match[1] if match else ''


def physical(address):
    # Conservative: unknown, loopback, bridge, PPP and other TUN routes are
    # inconclusive. Never assume an unrecognized interface bypasses a VPN.
    return bool(re.fullmatch(r'en[0-9]+', interface(address)))


def path_kind(address, config):
    """Describe one outer endpoint, not whether two devices use different ISPs."""
    target = ipaddress.ip_address(address)
    if target.version == 4:
        for host, mask in re.findall(r'\binet ([0-9.]+) netmask (0x[\da-fA-F]+)', config):
            netmask = str(ipaddress.IPv4Address(int(mask, 16)))
            if target in ipaddress.IPv4Network((host, netmask), strict=False):
                return 'same subnet'
    else:
        for host, length in re.findall(r'\binet6 ([\da-fA-F:]+)(?:%\w+)? prefixlen (\d+)', config):
            if target in ipaddress.IPv6Network((host, int(length)), strict=False):
                return 'same subnet'
    return 'public endpoint' if target.is_global else 'other non-public endpoint'


def endpoint(tunnel):
    for key in ('resolved_remote_addr', 'remote_addr'):
        target = tunnel.get(key)
        if isinstance(target, dict):
            target = target.get('url')
        if target:
            parsed = urlsplit(target if '://' in target else '//' + target)
            return str(ipaddress.ip_address(parsed.hostname))
    raise ValueError('Missing transport endpoint')


def direct_link(address, rows, details, *, paths=None, counters=None):
    matches = [r for r in rows if r.get('cidr', '').split('/')[0] == address]
    require(len(matches) == 1 and matches[0]['cost'] == 'p2p', 'No unambiguous direct peer')
    row = matches[0]
    data = [d for d in details if str(d['route']['peer_id']) == str(row['id'])]
    require(len(data) == 1, 'Missing matching peer details')
    connections = data[0]['peer']['conns']
    require(connections and all(c.get('secure_auth_level') == 'NetworkSecretConfirmed'
                               for c in connections), 'Missing authenticated link')
    for connection in connections:
        ip = endpoint(connection['tunnel'])
        nic = interface(ip)
        require(re.fullmatch(r'en[0-9]+', nic), 'Non-physical or unknown outer route')
        if paths is not None or counters is not None:
            kind = path_kind(ip, output('/sbin/ifconfig', nic))
            if paths is not None:
                paths.add(kind)
            if counters is not None:
                key = (kind, nic, ip, str(connection['conn_id']))
                require(key not in counters, 'Ambiguous transport')
                values = tuple(int(connection['stats'][k]) for k in ('tx_bytes', 'rx_bytes'))
                require(min(values) >= 0, 'Unexpected counter')
                counters[key] = values
    latency = str(row['lat_ms']).strip()
    loss = str(row['loss_rate']).strip()
    require(re.fullmatch(r'\d{1,6}(?:\.\d{1,3})?', latency)
            and re.fullmatch(r'\d{1,3}(?:\.\d{1,3})?%', loss), 'Unknown statistics')
    return float(latency), float(loss[:-1])


def traffic_delta(before, after):
    """Only return totals grouped by path. Reject handoffs and reset counters."""
    require(before and before.keys() == after.keys(), 'Link changed, repeat sample')
    totals = {}
    for key, (tx, rx) in after.items():
        sent, received = tx - before[key][0], rx - before[key][1]
        require(min(sent, received) >= 0, 'Link counters reset')
        x, y = totals.get(key[0], (0, 0))
        totals[key[0]] = (x + sent, y + received)
    return totals


def read_peers(cli, mac):
    rows, details = [json.loads(output(cli, '-p', PORTAL, '-o', 'json', *flags, 'peer'))
                     for flags in ([], ['-v'])]
    local = [r for r in rows if r['cost'] == 'Local']
    require(len(local) == 1 and local[0]['cidr'].split('/')[0] == mac, 'Wrong local node')
    return rows, details


def sample(cli, peers, name):
    def read():
        require(tunnel_matches(peers[name], peers['Mac']), 'Unexpected virtual route')
        counters = {}
        direct_link(peers[name], *read_peers(cli, peers['Mac']), counters=counters)
        return counters

    before = read()
    start = time.monotonic()
    time.sleep(5)
    totals = traffic_delta(before, read())
    print(name, 'EasyTier traffic including control packets over', round(time.monotonic()-start, 1), 's')
    for kind, (tx, rx) in sorted(totals.items()):
        print(kind, '| sent bytes:', tx, '| received bytes:', rx)


def tunnel_matches(peer, local):
    tun = interface(peer)
    return bool(re.fullmatch(r'utun\d+', tun) and
                local in output('/sbin/ifconfig', tun).split())


def service_running(name):
    status = output('/bin/launchctl', 'print', name, optional=True)
    return bool(re.search(r'^\s*state = running\s*$', status, re.M))


def report_sockets(peers, server):
    proxy = output('/usr/sbin/scutil', '--proxy')
    sockets = output('/usr/sbin/lsof', '-nP', '-a', '-c', 'RustDesk', '-i', '-Fn', optional=True)
    active = output('/usr/sbin/lsof', '-nP', '-a', '-c', 'RustDesk', '-iTCP',
                    '-sTCP:ESTABLISHED', '-Fn', optional=True)
    proxied = proxy_connection(proxy, sockets)
    print('System proxy enabled:', bool(re.search(r'\w+Enable\s+: 1', proxy)),
          '| matching RustDesk proxy socket observed:', proxied)
    print('ID server socket observed:', remote_socket(sockets, server, 21116),
          '| relay TCP socket established:', remote_socket(active, server, 21117))
    for label in ('Windows', 'Android'):
        ends = (re.escape(peers['Mac']), re.escape(peers[label]))
        pattern = rf'(?<![\d.]){ends[0]}:(?:\d+->{ends[1]}:{PORT}|{PORT}->{ends[1]}:\d+)\b'
        print(label, 'RustDesk overlay TCP established:', bool(re.search(pattern, active)))
    return not proxied


def remote_socket(sockets, host, port):
    return bool(re.search(r'->' + re.escape(host) + ':' + str(port) + r'\b', sockets))


def proxy_connection(proxy, sockets):
    for kind in ('HTTP', 'HTTPS', 'SOCKS'):
        port = re.search(rf'\b{kind}Port\s+: (\d+)\b', proxy)
        address = re.search(rf'\b{kind}Proxy\s+: (\S+)', proxy)
        if not port or not address:
            continue
        hosts = {'127.0.0.1', '[::1]', address[1]}
        if ':' in address[1]:
            hosts.add('[' + address[1].strip('[]') + ']')
        for host in hosts:
            if re.search('->' + re.escape(host) + ':' + port[1] + r'\b', sockets):
                return True
    return False


def live(args):
    require(sys.platform == 'darwin' and os.getuid() != 0, 'Run as desktop user')
    config, server = check(args.directory)
    peers = addresses(config)
    print('EasyTier launchd running:', service_running('system/' + LABEL))
    print('RustDesk daemon running:', service_running('system/com.carriez.RustDesk_service'),
          '| user agent running:',
          service_running(f'gui/{os.getuid()}/com.carriez.RustDesk_server'))
    settings = rd.audit(rd.PREFS, server)
    identity = tomllib.loads(input_bytes(rd.PREFS, 'RustDesk.toml').decode('utf-8'))
    print('ID key confirmed:', identity.get('key_confirmed') is True,
          '| password configured:', bool(identity.get('password')))
    configured = settings[rd.SERVER] and settings[rd.CONNECTION]
    print('Self-hosted network settings match:', configured)
    print('Permanent-only policy:', settings[rd.AUTH], '| access settings match:', settings[rd.ACCESS],
          '| private preferences:', settings[rd.PRIVATE])
    print('Direct IP enabled:', not settings[rd.DIRECT_OFF])
    if not settings[rd.DIRECT_OFF]:
        print('Configured direct port matches TCP 21118:', settings[rd.DIRECT_PORT])
        print('Verify PF and the live allowed/denied paths after every restart.')
    outside = physical(server['host'])
    print('Physical route to server:', outside)
    clean = report_sockets(peers, server['host'])
    if args.test_relay:
        require(outside and clean and configured
                and ipaddress.IPv4Address(server['host']).is_global, 'Check self-hosted server')
        check_coordination(server['host'])
        check_relay(server['host'], server['key'])
        return 0
    with status_client() as cli:
        if args.sample:
            sample(cli, peers, args.sample)
        rows, details = read_peers(cli, peers['Mac'])
    ready = set()
    for name in ('Windows', 'Android'):
        try:
            require(tunnel_matches(peers[name], peers['Mac']), 'Unexpected virtual route')
            paths = set()
            latency, loss = direct_link(peers[name], rows, details, paths=paths)
        except (ValueError, TypeError, KeyError, AttributeError):
            print('CHECK', name, 'offline, not authenticated P2P or route not confirmed')
        else:
            print('PASS', name, 'P2P, Mac tunnel and physical underlay, RTT', latency, 'ms, loss', loss, '%')
            print('Outer paths:', ', '.join(sorted(paths)))
            ready.add(name)
    if args.probe_windows or args.desktop or args.files:
        require('Windows' in ready and outside and clean and configured,
                'Check route and client settings before connecting')
        if args.probe_windows:
            elapsed = greeting_ms(peers['Windows'], source=peers['Mac'])
            print('PASS RustDesk greeting in', elapsed, 'ms (includes TCP setup, no login)')
        else:
            rd.verify_bundle()
            mode = 'file-transfer' if args.files else 'connect'
            url = f"rustdesk://{mode}/{peers['Windows']}:{PORT}"
            output('/usr/bin/open', '-a', rd.APP, url)
            print('Requested RustDesk window. Authenticate in the app.')
    return 0 if ready and outside and clean and configured else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Private Mac pairing folder')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--probe-windows', action='store_true', help='One pre-login greeting')
    action.add_argument('--desktop', action='store_true', help='Open Windows desktop via P2P')
    action.add_argument('--files', action='store_true', help='Open Windows file transfer via P2P')
    action.add_argument('--sample', choices=('Windows', 'Android'),
                        help='Observe 5 seconds of EasyTier traffic on each outer path, including control traffic')
    action.add_argument('--test-relay', action='store_true',
                        help='Self-hosted ID and relay loopback, about 64 KiB plus overhead. No desktop.')
    args = parser.parse_args()
    try:
        return live(args)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError,
            subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        print(f'CHECK ({type(exc).__name__}): inspect local services, pairing, CLI and routes.',
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
