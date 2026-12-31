"""Observe macOS lock, sleep or restart without triggering any of them.

Only a local time marker is written, and only with --mark. A socket does not
prove that an operator can see the screen or provide input. Test those separately.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import time

from check_mac import check, input_bytes, require
from desktop_probe import addresses, PORT
from mac_guard import installed
from mac_service import LABEL
from mac_status import output, service_running, tunnel_matches
import mac_rustdesk as rd

MARKER = 'mac-recovery.local.json'


def locked():
    raw = subprocess.run(['/usr/sbin/ioreg', '-n', 'Root', '-d', '1', '-a'], timeout=8,
                         check=True, capture_output=True).stdout
    root = plistlib.loads(raw)
    info = root[0] if isinstance(root, list) else root
    value = info.get('IOConsoleLocked')
    require(type(value) is bool, 'Lock state unavailable')
    return value


def boot_time():
    data = output('/usr/sbin/sysctl', '-n', 'kern.boottime')
    match = re.search(r'\bsec\s*=\s*(\d+)', data)
    require(match, 'Boot time unavailable')
    return int(match[1])


def power_events(text, after):
    """Do not count dark wakes or assertion messages as full wake-ups."""
    events = []
    for line in text.splitlines():
        match = re.match(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4})\s+'
                         r'(Sleep|Wake)\s+(Entering Sleep state|Wake from|DarkWake to FullWake)', line)
        if match:
            timestamp = datetime.strptime(match[1], '%Y-%m-%d %H:%M:%S %z').timestamp()
            if timestamp > after:
                events.append(match[2])
    return events


def observe(peers):
    sockets = output('/usr/sbin/lsof', '-nP', '-a', '-c', 'RustDesk',
                     '-iTCP', '-sTCP:ESTABLISHED', '-Fn', optional=True)
    incoming = []
    for name in ('Windows', 'Android'):
        if f"{peers['Mac']}:{PORT}->{peers[name]}:" in sockets:
            incoming.append(name)
    return {
        'locked': locked(),
        'easytier': service_running('system/' + LABEL),
        'rustdesk_service': service_running('system/com.carriez.RustDesk_service'),
        'rustdesk_user': service_running(f'gui/{os.getuid()}/com.carriez.RustDesk_server'),
        'tunnel': tunnel_matches(peers['Windows'], peers['Mac']),
        'filter_loaded_marker': installed(),
        'incoming_tcp': incoming,
    }


def watch(peers, seconds):
    start = time.monotonic()
    previous = None
    while True:
        state = observe(peers)
        elapsed = round(time.monotonic() - start, 1)
        if state != previous:
            print(elapsed, 's', json.dumps(state, sort_keys=True), flush=True)
            previous = state
        if elapsed >= seconds:
            break
        time.sleep(min(2, seconds - elapsed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--mark', action='store_true', help='Create a new baseline outside the checkout')
    group.add_argument('--compare', action='store_true', help='Check reboot and sleep/wake since baseline')
    group.add_argument('--watch', type=int, metavar='SECONDS', help='Print only changes for 1–1800 s')
    args = parser.parse_args()
    try:
        require(sys.platform == 'darwin' and os.getuid() != 0, 'Use the desktop account')
        directory = args.directory.expanduser().resolve(strict=True)
        config, server = check(directory)
        peers = addresses(config)
        if args.mark:
            marker = {'boot': boot_time(), 'start': time.time()}
            fd = os.open(directory / MARKER, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w', encoding='ascii') as f:
                json.dump(marker, f)
            print('Saved a new local time marker')
        elif args.compare:
            baseline = json.loads(input_bytes(directory, MARKER))
            before = baseline['boot']
            require(type(before) is int and 0 < before <= baseline['start'] <= time.time(),
                    'Invalid local baseline')
            log = output('/usr/bin/pmset', '-g', 'log')
            events = power_events(log, baseline['start'])
            print('Boot time is newer:', boot_time() > before,
                  '| observed sleep followed by full wake:',
                  'Sleep' in events and 'Wake' in events[events.index('Sleep')+1:])
        status = rd.audit(rd.PREFS, server)
        print('Self-hosted configuration matches:', status[rd.SERVER] and status[rd.CONNECTION])
        print('FileVault enabled:', 'is On' in output('/usr/bin/fdesetup', 'status'))
        require(args.watch is None or 1 <= args.watch <= 1800, 'Invalid interval')
        watch(peers, args.watch or 0)
        return 0
    except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError, AttributeError,
            subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
        print(f'CHECK ({type(exc).__name__}): verify local state and time marker.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
