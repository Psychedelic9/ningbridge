"""Small, authenticated functional check for this project's own RustDesk instance."""
import json
import os
import socket
import sys
import time
import uuid
from pathlib import Path

def varint(n):
    value = bytearray()
    while n > 127:
        value.append((n & 127) | 128)
        n >>= 7
    return bytes(value) + bytes([n])

def field(index, data):
    return varint((index << 3) + 2) + varint(len(data)) + data

def frame(data):
    b = len(data)
    n = 1 if b < 64 else 2
    return (b*4 + n-1).to_bytes(n,'little') + data

def exact(s, n):
    data = bytearray()
    while len(data) < n:
        more = s.recv(n-len(data))
        if not more:
            raise OSError("unexpected end of stream")
        data.extend(more)
    return bytes(data)

def recv_frame(s):
    b0=exact(s,1)
    n=int.from_bytes(b0+exact(s,b0[0]&3),'little') >> 2
    if not 1 <= n <= 8192:
        raise ValueError('bad response length')
    return exact(s,n)

def verify(host, key, size=512*1024):
    for port in (21115,21116):
        with socket.create_connection((host,port),timeout=6) as c:
            c.sendall(frame(field(20,b'')))
            reply=recv_frame(c)
            assert reply.startswith(varint(21*8+2)), 'expected TestNatResponse'
            print('PASS',port,'TCP NAT coordination')
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as c:
        c.settimeout(5)
        c.connect((host,21116))
        c.send(field(6,field(1,('9'+str(uuid.uuid4().int)[:9]).encode())))
        reply=c.recv(1024)
        assert reply.startswith(varint(7*8+2)), 'expected RegisterPeerResponse'
        print('PASS 21116 UDP registration')
    token=str(uuid.uuid4()).encode()
    req=frame(field(18, field(2,token)+field(6,key.encode())))
    with socket.create_connection((host,21117),timeout=10) as a, socket.create_connection((host,21117),timeout=10) as b:
        a.sendall(req)
        time.sleep(.12)
        b.sendall(req)
        time.sleep(.25)
        echo=os.urandom(64)
        a.sendall(echo)
        assert exact(b,len(echo))==echo
        blob=os.urandom(size)
        start=time.monotonic()
        b.sendall(blob)
        assert exact(a,len(blob))==blob
        elapsed=time.monotonic()-start
        print('PASS 21117 authenticated bidirectional relay:',size,'bytes in',round(elapsed,2),'s;',round(size*8/elapsed/1e6,3),'Mbps')

if __name__=='__main__':
    if sys.platform=='win32':
        data=json.loads((Path(__file__).resolve().parents[1]/'配对资料'/'RustDesk.json').read_text(encoding='utf-8'))
        verify(data['host'],data['key'],1024*1024)
    else:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1',9))
            local=s.getsockname()[0]
        verify(local,Path('/var/lib/personal-remote/hbbs/id_ed25519.pub').read_text().strip())
