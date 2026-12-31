#!/usr/bin/python3
"""One-time server setup. Refuse unrelated or partially existing resources."""
import base64
import hashlib
from pathlib import Path
import subprocess
import os
import pwd
import re
import secrets
import tomllib
import zipfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519

base=Path('/srv/personal-remote')
system=Path('/etc/systemd/system')
conf=Path('/etc/personal-remote')
var=Path('/var/lib/personal-remote')
accounts=('pr-et','pr-id','pr-relay')
units=('pr-edge','pr-quota','pr-et','pr-id','pr-hbbr')
env=dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin',LANG='C')
os.umask(0o077)

def run(*args):
    return subprocess.run(args,env=env,stdout=subprocess.PIPE,text=True,check=True).stdout

def make(d,mode=0o755,acct=None):
    d.mkdir()
    if acct:
        own(d,acct)
    d.chmod(mode)

def own(p,user):
    info=pwd.getpwnam(user)
    os.chown(p,info.pw_uid,info.pw_gid)

def write(path,data,mode=0o644,user=None,readgroup=None):
    with path.open('xb') as out:
        out.write(data.encode() if isinstance(data,str) else data)
    if user:
        own(path,user)
    if readgroup:
        os.chown(path,0,pwd.getpwnam(readgroup).pw_gid)
    path.chmod(mode)

def keys(kls):
    k=kls.generate()
    enc=serialization.Encoding.Raw
    secret=k.private_bytes(enc,serialization.PrivateFormat.Raw,serialization.NoEncryption())
    pub=k.public_key().public_bytes(enc,serialization.PublicFormat.Raw)
    return secret,pub

def b64(blob):
    return base64.b64encode(blob).decode()

def archive(src,digest,suffixes):
    import io
    content=Path(src).read_bytes()
    if hashlib.sha256(content).hexdigest()!=digest:
        raise SystemExit('release digest mismatch: '+src)
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        result={}
        for suffix in suffixes:
            name,=[name for name in z.namelist() if name.endswith('/'+suffix)]
            result[suffix]=z.read(name)
        return result

def main():
    if os.geteuid()!=0:
        raise RuntimeError('system deployment requires administrator privileges')
    for p in [base,conf,var]+[system/(unit+s) for unit in units for s in ('.service','.service.d')]:
        if os.path.lexists(p):
            raise RuntimeError(f'{p} already exists, aborting')
    for account in accounts:
        if subprocess.run(['/usr/bin/getent','passwd',account],stdout=subprocess.DEVNULL).returncode!=2:
            raise RuntimeError('existing service account: '+account)
    for row in run('ss','-lntuH').splitlines():
        if row.split()[4].split(':')[-1] in ('11010','21115','21116','21117','21118','21119'):
            raise RuntimeError('port no longer available')
    if re.search(r'table inet pr_(edge|quota)\b',run('nft','list','tables')):
        raise RuntimeError('existing private rule table')
    run('nft','--check','-f','edge.nft')
    files=archive('rd.zip','0565c41affe6c3f409b0bddfaf5a24ccbf3f64f5f8e3fec250b69a0d5f6bdbcf',('hbbs','hbbr'))
    files.update(archive('et-verified.zip','5778924eea15fc83f5019cbc26f578bb7d20e9e597c9306244d3561304b1329f',('easytier-core','easytier-cli')))
    rd_priv,rd_pub=keys(ed25519.Ed25519PrivateKey)
    et_priv,et_pub=keys(x25519.X25519PrivateKey)
    secret=secrets.token_urlsafe(32)
    et=Path('discovery.toml.example').read_text().replace('<REPLACE_SHARED_RANDOM_SECRET>',secret).replace('<REPLACE_SERVER_X25519_PRIVATE_KEY_BASE64>',b64(et_priv))
    settings=tomllib.loads(et)
    if not (settings['secure_mode']['enabled'] and settings['flags']['private_mode'] and settings['flags']['disable_relay_data'] and settings['flags']['no_tun']):
        raise RuntimeError('missing discovery safety settings')
    limits=Path('hbbr.env.example').read_text().splitlines()
    rate='\n'.join(s for s in limits if s and not s.startswith('#') and not s.startswith('KEY='))
    if rate.splitlines()!=['TOTAL_BANDWIDTH=1.4','SINGLE_BANDWIDTH=1.4','LIMIT_SPEED=1.0']:
        raise RuntimeError('unexpected bandwidth setting')
    for name in accounts:
        run('useradd','--system','--user-group','--no-create-home','--home-dir','/nonexistent','--shell','/sbin/nologin',name)
    make(base)
    make(base/'bin')
    make(conf,0o711)
    make(var,0o711)
    for name,acct in [('hbbs','pr-id'),('hbbr','pr-relay'),('easytier','pr-et'),('quota',None)]:
        make(var/name,0o700,acct)
    for name,data in files.items():
        write(base/'bin'/name,data,0o755)
    write(conf/'easytier.toml',et,0o640,readgroup='pr-et')
    write(conf/'et.pub',b64(et_pub)+'\n',0o600)
    write(var/'hbbs'/'id_ed25519',b64(rd_priv+rd_pub),0o600,'pr-id')
    write(var/'hbbs'/'id_ed25519.pub',b64(rd_pub),0o600,'pr-id')
    write(conf/'hbbr.env','KEY='+b64(rd_pub)+'\n'+rate+'\n',0o600)
    write(base/'quota.py',Path('quota.py').read_bytes())
    write(base/'edge.nft',Path('edge.nft').read_bytes())
    for unit in units:
        p=Path(unit+'.service')
        write(system/p,p.read_bytes())
        if unit not in ('pr-quota','pr-edge'):
            d=system/(p.name+'.d')
            make(d)
            write(d/'isolation.conf',Path('hardening.conf').read_bytes())
    run('/usr/bin/python3','-IB',base/'quota.py','init')
    run('systemd-analyze','verify',*(str(system/(u+'.service')) for u in units))
    print('Prepared dedicated Unix users, verified binaries, keys, quota state and systemd units. No services started.')


if __name__=='__main__':
    main()
