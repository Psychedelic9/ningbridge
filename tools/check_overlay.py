"""No-TUN, local P2P smoke test. Does not read the desktop password or log in."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess
import time

root = Path(__file__).resolve().parents[1]
binary = Path(os.environ['ProgramFiles']) / 'PersonalRemote'
flags = subprocess.CREATE_NO_WINDOW
server = '10.203.85.11'
node = 'bridge-host'


def peers(port):
    proc = subprocess.run([binary/'easytier-cli.exe','-p',f'127.0.0.1:{port}','-o','json','peer'],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6, creationflags=flags)
    if not proc.returncode:
        return json.loads(proc.stdout)
    return []


def available():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        return s.getsockname()[1]


def greeting(port):
    data = bytearray()
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=4) as conn:
            conn.settimeout(4)
            while len(data) < 128:
                block = conn.recv(128)
                if not block:
                    break
                data.extend(block)
                start = 1 + (data[0]&3)
                if len(data) < start:
                    continue
                size = int.from_bytes(data[:start],'little') >> 2
                if len(data) < start + size:
                    continue
                # RustDesk Message.Hash is protobuf field 9, containing two strings.
                return data[start] == 0x4a and data[start+2] == 0x0a and 0x12 in data[start+3:]
    except (socket.timeout,ConnectionError, OSError):
        pass
    return False


def check(profile):
    suffix = {'Android':13, 'Mac':12, 'Denied':24}[profile]
    ip=f'10.203.85.{suffix}'
    assert ipaddress.ip_address(ip).is_private
    original=peers(15888)
    assert any(row['hostname']==node and row['cost']=='Local' for row in original)
    if any(row['cidr'].split('/')[0]==ip for row in original):
        raise RuntimeError('Address already in use. Skipping simulation to avoid a conflict.')
    config = root/'配对资料'/('Mac.toml' if profile=='Mac' else 'Android.toml')
    listen=available()
    rpc=available()
    assert listen!=rpc
    args=[binary/'easytier-core.exe','-c',config,'--no-tun','true','--no-listener',
          '--ipv4',ip+'/24','--hostname','smoke-'+profile.lower(),
          '-r',f'127.0.0.1:{rpc}','--rpc-portal-whitelist','127.0.0.1/32',
          '--port-forward',f'tcp://127.0.0.1:{listen}/{server}:21118']
    p = subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                         cwd=config.parent, creationflags=flags)
    try:
        deadline=time.monotonic()+28
        found=False
        info=[]
        while time.monotonic() < deadline:
            time.sleep(1.2)
            if p.poll() is not None:
                raise RuntimeError('temporary client exited')
            info=peers(rpc)
            found=any(row['hostname']==node and row['cost']=='p2p' for row in info)
            if found and any(row['hostname']=='bridge-discovery' and row['cost']=='p2p' for row in info):
                break
        print(profile, [(row['hostname'],row['cost'],row['tunnel_proto']) for row in info
                       if row['hostname'] in (node, 'bridge-discovery','smoke-'+profile.lower())], flush=True)
        assert found, 'no P2P link to Windows'
        assert any(row['cost']=='Local' and row['cidr'].split('/')[0]==ip for row in info)
        ok=greeting(listen)
        if profile!='Denied' and not ok:
            time.sleep(2)
            ok=greeting(listen)
        assert ok == (profile!='Denied'), 'unexpected pre-login handshake result'
        print('PASS',profile,'standard pre-login handshake' if ok else 'no access from non-allowed virtual address',flush=True)
    finally:
        if p.poll() is None:
            p.terminate()
        p.wait(8)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('profile',choices=('Android','Mac','Denied'),nargs='+')
    for name in parser.parse_args().profile:
        check(name)
