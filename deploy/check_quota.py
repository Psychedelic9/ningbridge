#!/usr/bin/python3
"""Destructive only to a temporary test ledger inside an isolated network namespace."""
import json
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path
import quota as q


def exercise():
    boundary=q.dt.datetime.combine(q.dt.date(2024, 3, q.RESET_DAY), q.RESET_TIME, tzinfo=q.ZONE)
    assert q.cycle_at(boundary-q.dt.timedelta(seconds=1))=='2024-02'
    assert q.cycle_at(boundary.astimezone(q.dt.timezone.utc))=='2024-03'
    assert os.readlink('/proc/self/ns/net') != os.readlink('/proc/1/ns/net')
    assert not q.table_exists()
    assert not os.getenv('NOTIFY_SOCKET')
    q.run('/usr/sbin/ip', 'link', 'set', 'lo', 'up')
    q.HARD, q.WARN, q.RESERVE, q.WRITE_STEP = 100000, 20000, 4096, 4096
    when = ['2023-12']
    actions = []
    q.month = lambda: when[0]
    q.service = actions.append
    q.store(q.ledger(q.month(), 0, False))
    q.stopping = False
    t=threading.Thread(target=q.serve,daemon=True)
    t.start()
    time.sleep(.45)
    q.check_permit()
    assert q.read_kernel()==0
    assert actions==['start']
    with socket.socket() as server, socket.socket() as client:
        server.bind(('127.0.0.1',q.PORT))
        server.listen()
        client.settimeout(.55)
        client.connect(server.getsockname())
        tx, _ = server.accept()
        with tx:
            # Make this synthetic writer discard the unread test buffer at close.
            # Otherwise it can retransmit ~95 KB after the simulated new month.
            tx.setsockopt(socket.SOL_SOCKET,socket.SO_LINGER,struct.pack('ii',1,0))
            tx.sendall(b'w'*32000)
            assert len(client.recv(32000,socket.MSG_WAITALL))==32000
            time.sleep(2.2)
            assert q.load()['state']=='warning'
            tx.sendall(b'x'*155000)
            try:
                extra=client.recv(155000,socket.MSG_WAITALL)
            except socket.timeout:
                extra=b''
            assert len(extra) < 68000
            time.sleep(2.2)
            assert q.read_kernel() == q.HARD and q.load()['state']=='blocked'
            assert not q.PERMIT.exists() and actions==['start','stop']
    with socket.socket() as other, socket.socket() as reader:
        other.bind(('127.0.0.1',0))
        other.listen()
        reader.connect(other.getsockname())
        server,_=other.accept()
        with server:
            server.sendall(b'OK')
            assert reader.recv(2)==b'OK'
    q.stopping=True
    t.join(4)
    assert not t.is_alive()
    assert q.boot()==(when[0],q.HARD)
    assert not q.PERMIT.exists()
    q.nft('delete','table','inet',q.TABLE)
    assert q.boot()==(when[0],q.HARD)
    assert not q.PERMIT.exists()
    q.stopping=False
    t=threading.Thread(target=q.serve,daemon=True)
    t.start()
    time.sleep(.45)
    assert not q.PERMIT.exists()
    when[0]='2024-01'
    time.sleep(2.25)
    # The kernel may still retransmit a previous connection's FIN after the reset.
    new_used=q.read_kernel()
    print('cycle transition:',q.PERMIT.exists(),new_used,actions)
    assert q.PERMIT.exists() and new_used < q.WARN and actions[-1]=='start'
    assert json.loads((q.ROOT/'2023-12.json').read_text())['state']=='blocked'
    q.stopping=True
    t.join(4)
    assert not t.is_alive()
    q.store(q.ledger(when[0],1234,True))
    q.nft('delete','table','inet',q.TABLE)
    resumed=q.boot()
    assert resumed[0]==when[0] and resumed[1]>=1234+q.RESERVE
    (q.ROOT/q.STATE).write_text('{}')
    try:
        q.boot()
        raise AssertionError('corrupt state was accepted')
    except KeyError:
        assert not q.PERMIT.exists()
    print("PASS kernel quota, warning, disable, isolation, warm/cold restart, month change, shutdown reserve, corrupt state")


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as root:
        q.ROOT=Path(root)
        q.PERMIT=q.ROOT/'permit'
        exercise()
