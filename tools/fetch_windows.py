"""Download signed/published upstream Windows packages with release-pinned SHA256."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import hashlib
import subprocess
import time

root = Path(__file__).resolve().parents[1] / "artifacts"
packages = [
    ("EasyTier/EasyTier/v2.7.2", "easytier-windows-x86_64-v2.7.2.zip", 42236689, "db80fa6721df18cd2a11df9a9ee5061fc39d6ce2ffca005f213eb2b5d9c8bc95"),
    ("rustdesk/rustdesk/1.5.5", "rustdesk-1.5.5-x86_64.exe", 26389016, "24102101febd3cecd44a31b015c36221bb21bd5369a580435252b43353888cd9"),
]
def get(release, name, start, end):
    url = "https://github.com/%s/releases/download/%s/%s" % (*release.rsplit("/",1),name)
    path = root / (name+"."+str(start)+".block")
    for attempt in range(8):
        if path.exists() and path.stat().st_size==end-start+1:
            return path
        proc = subprocess.run(["curl.exe","--proto","=https","--proto-redir","=https","-sfL",
                               "--connect-timeout","15","--max-time","120","--range",f"{start}-{end}",
                               "--output",str(path),"--write-out","%{http_code}",url],capture_output=True)
        if proc.returncode==0 and proc.stdout==b"206" and path.stat().st_size==end-start+1:
            return path
        time.sleep(2+attempt)
    raise RuntimeError(f"{name}, block {start} unavailable")

def download():
    root.mkdir(exist_ok=True)
    block=2*1024*1024
    with ThreadPoolExecutor(5) as pool:
        for release, name, size, expected in packages:
            out=root/name
            if out.exists():
                if hashlib.sha256(out.read_bytes()).hexdigest()!=expected:
                    raise RuntimeError('Existing file checksum mismatch')
                continue
            jobs=[pool.submit(get,release,name,offset,min(offset+block,size)-1) for offset in range(0,size,block)]
            for number,job in enumerate(as_completed(jobs),1):
                job.result()
                print(f"{name}: {number}/{len(jobs)}",flush=True)
            data=b"".join(j.result().read_bytes() for j in jobs)
            if len(data)!=size or hashlib.sha256(data).hexdigest()!=expected:
                raise RuntimeError('Package failed verification')
            with out.open("xb") as f:
                f.write(data)
            print(f"{name} SHA256 verified",flush=True)

if __name__ == "__main__":
    download()
