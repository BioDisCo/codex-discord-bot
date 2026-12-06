#!/usr/bin/env python3
"""Receive the administrator's committed source tree; run the installer as codex.

This is deliberately not a privilege boundary between the enrolled operator and
codex: the operator may supply new application code. It never runs as root.
"""
import os
from pathlib import Path, PurePosixPath
import pwd
import shutil
import subprocess
import sys
import tarfile
import tempfile

FILES = {'install.sh', 'access.py', 'requirements.txt', 'README.md', 'SECURITY.md', 'bot.env.example'}
TREES = {'bridge', 'docs', 'images', 'scripts', 'tests'}
REQUIRED = {'access.py', 'requirements.txt', 'README.md', 'SECURITY.md', 'bot.env.example', 'scripts/install-user.sh'}
MAX_BYTES = 32 * 1024 * 1024
MAX_ENTRIES = 4096


def unpack(stream, target):
    """Extract only regular source files; reject unsafe paths and archive links."""
    total = 0
    seen = set()
    count = 0
    with tarfile.open(fileobj=stream, mode='r|*') as tar:
        for member in tar:
            count += 1
            name = member.name
            p = PurePosixPath(name)
            if (count > MAX_ENTRIES or not p.parts or p.is_absolute() or
                    '..' in p.parts or '\\' in name or name.startswith('./') or
                    not (member.isdir() or member.isfile()) or p in seen or
                    len(name) > 1024 or member.size < 0):
                raise ValueError('Unsafe source archive')
            seen.add(p)
            total += member.size
            if total > MAX_BYTES:
                raise ValueError('Source archive too large')
            # Skip repository metadata and CI. Never import deployment state.
            if not ((len(p.parts) == 1 and p.parts[0] in FILES) or p.parts[0] in TREES):
                continue
            out = target.joinpath(*p.parts)
            if member.isdir():
                out.mkdir(parents=True, exist_ok=True)
            else:
                out.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as src, out.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
                out.chmod(0o700 if member.mode & 0o111 else 0o600)
    if not all((target / name).is_file() for name in REQUIRED):
        raise ValueError('Incomplete source archive')


def main():
    if os.getuid() == 0 or pwd.getpwuid(os.getuid()).pw_name != 'codex':
        raise SystemExit('Run only as the unprivileged codex service account.')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='codex-source-') as tmp:
        target = Path(tmp)
        unpack(sys.stdin.buffer, target)
        result = subprocess.run(['/bin/bash', str(target / 'scripts/install-user.sh'), 'upgrade'], cwd=target)
        return result.returncode


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, tarfile.TarError) as exc:
        print('Update rejected:', exc, file=sys.stderr)
        raise SystemExit(1)
