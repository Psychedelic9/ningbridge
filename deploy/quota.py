#!/usr/bin/python3
"""Fail-closed, per-service egress guard. No shell commands or global firewall edits."""
import datetime as dt
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

ZONE = dt.timezone(dt.timedelta(hours=8))
ROOT = Path('/var/lib/personal-remote/quota')
PERMIT = Path('/run/pr-quota/permit')
TABLE = 'pr_quota'
RELAY = 'pr-hbbr.service'
PORT = 21117
WARN = 8_000_000_000
HARD = 10_000_000_000
RESERVE = 8 * 1024**2
WRITE_STEP = 1 * 1024**2
STATE = 'ledger.json'
stopping = False


# Set this before initial provisioning. Days 1..28 occur in every month.
RESET_DAY = 1
RESET_TIME = dt.time(0, 0, 0)


def reset_label():
    return f'day {RESET_DAY:02d} {RESET_TIME:%H:%M:%S} +08:00'


def cycle_at(instant):
    """Return the year and month in which the current billing period started."""
    if not 1 <= RESET_DAY <= 28 or instant.utcoffset() is None:
        raise ValueError('Check reset day and timezone')
    local = instant.astimezone(ZONE)
    start = dt.datetime.combine(local.date().replace(day=RESET_DAY), RESET_TIME, tzinfo=ZONE)
    if local < start:
        start = start.replace(day=1) - dt.timedelta(days=1)
    return start.strftime('%Y-%m')


def month():
    return cycle_at(dt.datetime.now(ZONE))


def run(*argv, data=None):
    return subprocess.run(argv, input=data, text=True, check=True,
                          stdout=subprocess.PIPE, timeout=5).stdout


def nft(*argv, data=None):
    return run('/usr/sbin/nft', *argv, data=data)


def message(priority, text):
    print(f'<{priority}>{text}', flush=True)


def notify(text):
    path = os.getenv('NOTIFY_SOCKET')
    if not path:
        return
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.connect('\0' + path[1:] if path.startswith('@') else path)
        s.sendall(text.encode())


def write_atomic(path, data):
    tmp = path.with_suffix('.pending')
    with tmp.open('w', encoding='utf-8') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def ledger(period, used, live):
    used = min(used, HARD)
    return dict(version=1, month=period, accounted_bytes=used,
                reserved_until=min(HARD, used + RESERVE) if live else used,
                warning_bytes=WARN, stop_bytes=HARD,
                state='blocked' if used >= HARD else 'warning' if used >= WARN else 'normal')


def store(record):
    write_atomic(ROOT / STATE, json.dumps(record, sort_keys=True) + '\n')


def load():
    obj = json.loads((ROOT / STATE).read_text(encoding='utf-8'))
    used = obj['accounted_bytes']
    reserved = obj['reserved_until']
    when = dt.datetime.strptime(obj['month'], '%Y-%m').strftime('%Y-%m')
    if (when != obj['month'] or when > month() or type(used) != int or
            type(reserved) != int or not 0 <= used <= reserved <= HARD or
            obj not in (ledger(when, used, True), ledger(when, used, False))):
        raise RuntimeError('Invalid billing state or system clock')
    return obj


def table_exists():
    tables = json.loads(nft('-j', 'list', 'tables'))['nftables']
    return any(it.get('table', {}).get('name') == TABLE and
               it['table']['family'] == 'inet' for it in tables)


def replace_quota(used):
    # A single nft transaction, limited exclusively to our own table.
    prefix = f'delete table inet {TABLE}\n' if table_exists() else ''
    nft('-f', '-', data=prefix + f'''
table inet {TABLE} {{
  quota allowance {{ over {HARD} bytes used {used} bytes }}
  chain relay_out {{
    type filter hook output priority 5; policy accept;
    tcp sport {PORT} limit rate over 200 kbytes/second burst 256 kbytes drop
    tcp sport {PORT} quota name "allowance" drop
  }}
}}
''')


def read_kernel():
    items = json.loads(nft('-j', 'list', 'table', 'inet', TABLE))['nftables']
    q, = [it['quota'] for it in items if 'quota' in it]
    hook, = [it['chain'] for it in items if 'chain' in it]
    rules = [it['rule']['expr'] for it in items if 'rule' in it]
    match = {'match': {'op': '==', 'left': {'payload': {'protocol': 'tcp', 'field': 'sport'}}, 'right': PORT}}
    limit = {'limit': {'rate': 200, 'burst': 256, 'per': 'second', 'inv': True,
                       'rate_unit': 'kbytes', 'burst_unit': 'kbytes'}}
    if (hook['hook'] != 'output' or hook['name'] != 'relay_out' or
            rules != [[match, limit, {'drop': None}], [match, {'quota': 'allowance'}, {'drop': None}]] or
            q['name'] != 'allowance' or q['bytes'] != HARD or not q['inv'] or
            type(q.get('used', 0)) != int or q.get('used', 0) < 0):
        raise RuntimeError('Unexpected relay egress guard rules')
    return min(HARD, q.get('used', 0))


def service(action):
    run('/usr/bin/systemctl', '--no-block', action, RELAY)


def allow(period):
    write_atomic(PERMIT, period + '\n')


def disallow():
    PERMIT.unlink(missing_ok=True)


def check_permit():
    period = month()
    if (PERMIT.read_text().strip() != period or load()['month'] != period or
            read_kernel() >= HARD):
        raise RuntimeError('No valid relay permit')


def boot():
    disallow()
    obj = load()
    period = month()
    if obj['month'] < period:
        used = 0
    elif table_exists():
        used = max(obj['accounted_bytes'], read_kernel())
    else:
        # Charge the last reserved interval after a cold boot or unclean shutdown.
        used = obj['reserved_until']
    store(ledger(period, used, True))
    replace_quota(used)
    used = read_kernel()
    if used < HARD:
        allow(period)
    return period, used


def serve():
    period, saved = boot()
    blocked = saved >= HARD
    warned = saved >= WARN
    written = time.monotonic()
    if blocked:
        message(4, f'{period} relay disabled at monthly limit')
    else:
        service('start')
    notify('READY=1')
    while not stopping:
        now = month()
        used = read_kernel()
        if used < saved or now < period:
            raise RuntimeError('Clock or relay counter moved backwards')
        if now != period:
            # A new month gets its own counter. The change is an atomic transaction.
            disallow()
            write_atomic(ROOT / (period + '.json'), json.dumps(ledger(period, used, False)) + '\n')
            store(ledger(now, 0, True))
            replace_quota(0)
            period, saved, warned, blocked = now, 0, False, False
            used = read_kernel()
            allow(period)
            service('start')
            message(5, f'New billing period {period}, relay enabled')
        changed = False
        if used >= WARN and not warned:
            message(4, f'{period} WARNING relay egress {used} bytes; stop at {HARD}')
            warned, changed = True, True
        if used >= HARD and not blocked:
            disallow()
            service('stop')
            message(3, f'{period} STOP relay disabled, egress quota exhausted')
            blocked, changed = True, True
        if changed or used - saved >= WRITE_STEP or (used > saved and time.monotonic() - written >= 60):
            store(ledger(period, used, True))
            saved, written = used, time.monotonic()
        notify(f'WATCHDOG=1\nSTATUS={period} egress {used}/{HARD} bytes; ' +
               ('blocked' if blocked else 'warning' if warned else 'enabled'))
        time.sleep(2)
    # Systemd stops the dependent relay before sending us SIGTERM.
    disallow()
    current = read_kernel()
    if current < saved:
        raise RuntimeError('Counter rollback during shutdown')
    store(ledger(period, current, False))


def on_exit(*_args):
    global stopping
    stopping = True


def main():
    os.umask(0o077)
    mode, = sys.argv[1:]
    if mode == 'init':
        if (ROOT / STATE).exists() or table_exists():
            raise RuntimeError('Initialization refused: existing quota state')
        store(ledger(month(), 0, False))
    elif mode == 'check':
        check_permit()
    elif mode == 'status':
        print(json.dumps({'ledger': load(), 'live_bytes': read_kernel(), 'permit': PERMIT.is_file(),
                          'reset': reset_label()}))
    elif mode == 'serve':
        signal.signal(signal.SIGTERM, on_exit)
        signal.signal(signal.SIGINT, on_exit)
        try:
            serve()
        except BaseException:
            disallow()
            service('stop')
            raise
    else:
        raise ValueError('Unknown quota command')


if __name__ == '__main__':
    main()
