"""Create a disposable random file and check a RustDesk round trip locally.

The two files must exist independently. No network, overwrite or automatic cleanup.
"""
import argparse
import hashlib
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected a regular file')
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def create(directory, mib):
    if not 1 <= mib <= 64:
        raise ValueError('Choose 1–64 MiB')
    directory.mkdir(mode=0o700)
    for folder in ('outbox', 'return'):
        (directory / folder).mkdir(mode=0o700)
    sample = directory / 'outbox' / ('nb-' + secrets.token_hex(6) + '.bin')
    with sample.open('xb') as target:
        for _ in range(mib):
            target.write(os.urandom(1024 * 1024))
    fingerprint = digest(sample)
    with (directory / 'SHA256SUMS').open('x', encoding='ascii') as manifest:
        manifest.write(f'{fingerprint}  {sample.name}\n')
    return sample.name, fingerprint


def verify(directory):
    original, = (directory / 'outbox').glob('nb-*.bin')
    back = directory / 'return' / original.name
    if any(p.is_symlink() for p in (original.parent, back.parent, directory / 'SHA256SUMS')):
        raise ValueError('Linked test inputs')
    if original.samefile(back) or original.stat().st_size != back.stat().st_size:
        raise ValueError('Expected an independent copy of the same size')
    expected = digest(original)
    if (directory / 'SHA256SUMS').read_text(encoding='ascii') != f'{expected}  {original.name}\n':
        raise ValueError('Original changed')
    if digest(back) != expected:
        raise ValueError('Returned file changed')
    return back.stat().st_size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['create', 'verify'])
    parser.add_argument('directory', type=Path, help='New local test folder outside this checkout')
    parser.add_argument('--mib', type=int, default=8)
    args = parser.parse_args()
    try:
        directory = args.directory.expanduser().resolve()
        if directory.is_relative_to(ROOT):
            raise ValueError('Keep test files outside the checkout')
        if args.operation == 'create':
            filename, fingerprint = create(directory, args.mib)
            print('Send only outbox/' + filename + ' and receive it into return/.')
            print('Reference SHA-256:', fingerprint)
        else:
            print('PASS independent round-trip files match SHA-256, bytes:', verify(directory))
        return 0
    except (OSError, ValueError, RuntimeError):
        print('FAIL: check test folder, independent copies, sizes and SHA-256.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
