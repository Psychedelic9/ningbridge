"""Test the installed quota engine and a second hbbr only inside an isolated network.
Run as root with unshare --net /usr/bin/python3 -IB - < check_relay_limit.py
Uses a temp ledger, a one-off unrelated test key and a subprocess instead of live systemd.
"""
import base64
import importlib.util
import os
from pathlib import Path
import pwd
import socket
import subprocess
import tempfile
import threading
import time
import uuid

if os.readlink('/proc/self/ns/net') == os.readlink('/proc/1/ns/net'):
    raise SystemExit('Requires an isolated network namespace')
if os.environ.get('NOTIFY_SOCKET') or socket.if_nameindex() != [(1,'lo')]:
    raise SystemExit('Isolated loopback required')
base=Path('/srv/personal-remote')
spec=importlib.util.spec_from_file_location('personal_quota_test',base/'quota.py')
q=importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)
q.run('/usr/sbin/ip','link','set','lo','up')
# hbbr treats 127.0.0.1 as its administration endpoint. This test-only
# documentation address belongs solely to lo in the isolated namespace.
q.run('/usr/sbin/ip','addr','add','192.0.2.2/32','dev','lo')
q.WARN,q.HARD,q.RESERVE,q.WRITE_STEP=24000,119000,4096,4096
now=['2023-12']
q.month=lambda:now[0]
running=[]
actions=[]
account=pwd.getpwnam('pr-relay')
key=base64.b64encode(os.urandom(32))
txbytes=os.urandom(40000)
addr=('192.0.2.2',21117)


def stop():
    while running:
        p=running.pop()
        if p.poll() is None:
            p.terminate()
            p.wait(4)


def manage(action):
    if action=='start':
        q.check_permit()
        if not running:
            env={'KEY':key.decode(),'TOTAL_BANDWIDTH':'1.4','SINGLE_BANDWIDTH':'1.4','LIMIT_SPEED':'1.0',
                 'RUST_LOG':'warn','TOKIO_WORKER_THREADS':'2'}
            p=subprocess.Popen([base/'bin/hbbr'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,env=env,user=account.pw_uid,group=account.pw_gid,extra_groups=[],cwd='/')
            running.append(p)
    else:
        assert action=='stop'
        stop()
    actions.append(action)


def until(test):
    for _ in range(65):
        if test():return
        time.sleep(.1)
    raise AssertionError('timeout waiting for isolated relay')


def send_test(exhaust=False):
    token=str(uuid.uuid4()).encode()
    body=b'\x12'+bytes([len(token)])+token+b'\x32'+bytes([len(key)])+key
    req=b'\x92\x01'+bytes([len(body)])+body
    packet=(4*len(req)+1).to_bytes(2,'little')+req
    with socket.create_connection(addr,timeout=4) as a, socket.create_connection(addr,timeout=4) as b:
        a.sendall(packet)
        time.sleep(.1)
        b.sendall(packet)
        time.sleep(.2)
        a.sendall(txbytes)
        got=bytearray()
        while len(got)<len(txbytes):
            piece=b.recv(len(txbytes)-len(got))
            if not piece:break
            got.extend(piece)
        assert got==txbytes, ('incomplete data',len(got),q.read_kernel())
        if not exhaust:return
        until(lambda:q.load()['state']=='warning')
        assert running and q.PERMIT.exists()
        print('PASS warning at',q.read_kernel(),'test bytes')
        a.sendall(txbytes*5)
        until(lambda:actions==['start','stop'])
        assert not running and not q.PERMIT.exists()
        assert q.read_kernel()==q.HARD and q.load()['state']=='blocked'


def exercise():
    q.service=manage
    q.store(q.ledger(now[0],0,False))
    t=threading.Thread(target=q.serve,daemon=True)
    t.start()
    try:
        until(lambda:actions==['start'])
        time.sleep(.5)
        assert running and running[0].poll() is None
        send_test(True)
        with socket.socket() as conn:
            conn.settimeout(.8)
            assert conn.connect_ex(addr)!=0
        print('PASS kernel cap and actual test hbbr exit; no new connection')
        with socket.socket() as server, socket.socket() as client:
            server.bind(('127.0.0.1',0))
            server.listen()
            client.connect(server.getsockname())
            another,_=server.accept()
            with another:
                another.sendall(b'ok')
                assert client.recv(2)==b'ok'
        print('PASS unrelated test port still usable')
        now[0]='2024-01'
        until(lambda:actions==['start','stop','start'])
        time.sleep(.45)
        send_test()
        print('PASS rollover with real hbbr and second authenticated transfer')
    finally:
        q.stopping=True
        t.join(5)
        stop()
    assert not t.is_alive()


with tempfile.TemporaryDirectory(prefix="pr-limit-isolated-") as work:
    q.ROOT=Path(work)
    q.PERMIT=q.ROOT/'test-permit'
    assert not q.table_exists()
    exercise()
