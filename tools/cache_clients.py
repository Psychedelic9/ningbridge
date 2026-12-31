"""Fetch published clients and check their pinned size and SHA-256 locally."""
import argparse
import hashlib
import os
import random
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / '安装包'
scratch = root / 'artifacts' / 'chunks'
et = 'https://github.com/EasyTier/EasyTier/releases/download/v2.7.2/'
rd = 'https://github.com/rustdesk/rustdesk/releases/download/1.5.5/'
releases = [
    (et, 'Android-ARM64', 'app-arm64-release.apk', 30218118, 'd64912c20a9af08ee98dce39f83fcf7b35d39a953d84e89df137e4e5acb2fbfe'),
    (rd, 'Android-ARM64', 'rustdesk-1.5.5-aarch64-signed.apk', 29335738, '44070174170b24618cb8539355173fa2e5bb158835a408a751ac52c58baea67f'),
    (et, 'Mac-Apple-Silicon', 'easytier-gui_2.7.2_aarch64.dmg', 14076946, '419d93abb87cf321685a42c4a0bb5379fb63f306ac9e517f7fb6f22a56f30bff'),
    (rd, 'Mac-Apple-Silicon', 'rustdesk-1.5.5-aarch64.dmg', 31416044, '9ba7e31579d205f8e45aa2701f476f0bd42800f816a98167adec51202c98eb0a'),
    (et, 'Mac-Intel', 'easytier-gui_2.7.2_x64.dmg', 15848104, '46c56915d45de5b8e35dc6e690875ee6967e78cf2b83259b8702384cc55097a8'),
    (rd, 'Mac-Intel', 'rustdesk-1.5.5-x86_64.dmg', 38140478, '394f9951c073bc5c6e26a99fe91da84f97287fb4ba933f626bd1afeb90a0120c')
]

# Optional unprivileged status client. The signed GUI DMG already contains
# the core used by launchd. Keep the default GUI bundles unchanged.
mac_cli = {
    'apple-silicon': (et, 'Mac-Apple-Silicon', 'easytier-macos-aarch64-v2.7.2.zip',
                      39071391, '03f862277038030a58b875c2d091a3933727669bc1ad1ec77dda90bd15ccf9ab'),
    'intel': (et, 'Mac-Intel', 'easytier-macos-x86_64-v2.7.2.zip',
              43180991, 'e9b7faff2c159d5a50d4a14c276f9115931d368df1950e717bca9895276f4797'),
}


def verified(path, digest, size=None):
    if not path.exists():
        return False
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'not a regular package: {path.name}')
    if size is not None and path.stat().st_size != size:
        raise ValueError(f'bad size: {path.name}')
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise ValueError(f'bad digest: {path.name}')
    return True


def block(url, filename, start, end):
    path = scratch / (filename + '.' + str(start))
    for attempt in range(8):
        if path.is_file() and path.stat().st_size == end - start + 1:
            return path
        offset=path.stat().st_size if path.exists() else 0
        if offset > end - start + 1:
            raise ValueError('Unexpected partial file')
        piece=path.with_name(path.name+'.inprogress')
        curl = 'curl.exe' if os.name == 'nt' else 'curl'
        proc = subprocess.run([curl, '-q', '--proto', '=https', '--proto-redir', '=https', '-fsSL',
                               '--connect-timeout', '14', '--max-time', '100', '--speed-time','32',
                               '--speed-limit','4000','--range', f'{start+offset}-{end}', '--output', piece,
                               '--write-out','%{http_code}', url],capture_output=True)
        if proc.stdout == b'206' and piece.is_file() and piece.stat().st_size+offset <= end-start+1:
            with path.open('ab') as f:
                f.write(piece.read_bytes())
            if path.stat().st_size == end-start+1:
                return path
        time.sleep(1.5 * attempt + random.random())
    raise RuntimeError(f'missing {filename} block {start}')


def fetch(items):
    step = 2 * 1024**2
    scratch.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        for base, platform, filename, size, expected in items:
            target = out/platform/filename
            if verified(target, expected, size):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            # Reuse complete ranges from a resumable HTTPS request if present.
            # No range is trusted until the assembled release digest verifies.
            for ext in ('.download', '.part'):
                partial = root / 'artifacts' / (filename + ext)
                if not partial.exists():
                    continue
                with partial.open('rb') as fh:
                    for pos in range(0, min(partial.stat().st_size, size) // step * step, step):
                        chunk = scratch / (filename + '.' + str(pos))
                        data = fh.read(step)
                        if len(data) == step and not chunk.exists():
                            chunk.write_bytes(data)
            jobs = [pool.submit(block, base+filename, filename, start, min(size,start+step)-1)
                    for start in range(0,size,step)]
            for n, job in enumerate(as_completed(jobs), 1):
                job.result()
                print(f'{filename}: {n}/{len(jobs)}',flush=True)
            data = b''.join(job.result().read_bytes() for job in jobs)
            if len(data) != size or hashlib.sha256(data).hexdigest() != expected:
                raise RuntimeError(f'bad package: {filename}')
            if not verified(target, expected, size):
                tmp = scratch/(filename+'.verified')
                tmp.write_bytes(data)
                tmp.rename(target)
            print(f'PASS {filename}', flush=True)


def manifest(items):
    for _, platform, filename, size, expected in items:
        target = out/platform/filename
        if not verified(target, expected, size):
            raise FileNotFoundError(f'unavailable {filename}')
    for platform in {item[1] for item in items}:
        rows=[f'{sha}  {filename}' for _, p, filename, _, sha in items if p==platform]
        (out/platform/'SHA256SUMS.txt').write_bytes(('\n'.join(rows)+'\n').encode('ascii'))
    print(f'PASS {len(items)} selected installers, manifests saved')


def select_packages(target=None):
    groups = {
        'android': {'Android-ARM64'},
        'apple-silicon': {'Mac-Apple-Silicon'},
        'intel': {'Mac-Intel'},
        'mac': {'Mac-Apple-Silicon', 'Mac-Intel'},
    }
    if target is None:
        return list(releases)
    platforms = groups[target]
    return [r for r in releases if r[1] in platforms]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    for target in ('android', 'mac', 'apple-silicon', 'intel'):
        group.add_argument('--'+target, dest='platform', action='store_const', const=target)
    parser.add_argument('--verify', action='store_true', help='Only check local files, without downloading.')
    parser.add_argument('--cli', action='store_true',
                        help='Only fetch the optional EasyTier CLI archive for the selected Mac chip.')
    args = parser.parse_args()
    if args.cli and args.platform not in mac_cli:
        parser.error('--cli needs --apple-silicon or --intel')
    items = [mac_cli[args.platform]] if args.cli else select_packages(args.platform)
    if not args.verify:
        fetch(items)
    if args.cli:
        # Do not replace the DMG checksums used by bundle.ps1.
        _, platform, name, size, digest = items[0]
        if not verified(out / platform / name, digest, size):
            raise FileNotFoundError('Missing CLI archive')
        print('PASS EasyTier CLI archive')
    else:
        manifest(items)


if __name__ == '__main__':
    main()
