#!/usr/bin/env python3
"""Local channel administration. Never run from a Discord message."""
import argparse
import asyncio
import fcntl
import os
from pathlib import Path
import subprocess
import shutil
import tempfile
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(BASE))
from access import change, load, parse_url
from appserver import ENV, is_verified, verified_path
from channelctl import verify


def run_channel(action, key, *, capture=False):
    return subprocess.run([str(HERE / 'run-channel'), action, *map(str, key)],
                          env=ENV, cwd=HERE, capture_output=capture, text=True,
                          check=False)


def add_channel(key):
    # Do not publish an allowlist change until the channel has authenticated
    # and passed its independent live verification. Existing active, verified
    # sessions are not touched.
    if not is_verified(key):
        status = run_channel('status', key, capture=True)
        if status.returncode != 0 or 'Logged in using ChatGPT' not in ((status.stdout or '') + (status.stderr or '')):
            if not sys.stdin.isatty():
                raise RuntimeError('Interactive device login needed; run this command in an SSH terminal.')
            verified_path(key).unlink(missing_ok=True)
            if run_channel('login', key).returncode:
                raise RuntimeError('Device login failed; channel not added.')
        asyncio.run(verify(key))
        if not is_verified(key):
            raise RuntimeError('Verification record missing; channel not added.')
    change(BASE, 'add', key)
    print('Authorized and verified:', url(key))


def url(key):
    return f'https://discord.com/channels/{key[0]}/{key[1]}'


LEGACY = ('bot.py','run-codex','run-shell','run-fetch','research.py','jobs.py',
          'fetch_public.py','cleanup-research','research-build','config.toml',
          'init.sh','codex-discord.service')


def archive_legacy():
    # Only known obsolete code. Never touch bot.env, channels.json, v6,
    # .venv, user files, or Podman images/volumes. Keep reversible backup.
    candidates = [BASE / name for name in LEGACY if (BASE / name).exists() or (BASE / name).is_symlink()]
    if not candidates:
        print('No legacy files to archive.')
        return
    dest = Path(tempfile.mkdtemp(prefix='legacy-', dir=BASE))
    for path in candidates:
        shutil.move(str(path), str(dest / path.name))
    print('Archived obsolete v1–v5 files in:', dest)
    print('No research workspace, OAuth login or Podman volume was removed.')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, prog='codex-discord')
    sub = p.add_subparsers(dest='action', required=True)
    for name in ('add', 'remove'):
        sp = sub.add_parser(name, help='Authenticate, verify and allow a discussion' if name == 'add' else 'Revoke access; preserve workspace and login')
        sp.add_argument('url')
    sub.add_parser('list', help='List channels and verification status')
    sub.add_parser('archive-legacy', help='Move unused pre-v6 files into a private backup')
    s = sub.add_parser('invokers', help='Configure who can invoke Codex')
    s.add_argument('mode', choices=('owner','all'))
    a = p.parse_args(argv)
    os.umask(0o077)
    # Serialize administrative operations without holding the short-lived
    # access file lock during OAuth or model calls.
    with (BASE / '.manage.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if a.action == 'add':
            add_channel(parse_url(a.url))
        elif a.action == 'remove':
            k = parse_url(a.url)
            change(BASE, 'remove', k)
            print('Revoked:', url(k), '(workspace and login kept; running work will be stopped)')
        elif a.action == 'archive-legacy':
            archive_legacy()
        elif a.action == 'invokers':
            change(BASE, 'invokers', a.mode)
            print('Invokers:', a.mode)
        else:
            mode, keys = load(BASE)
            print('Invokers:', mode)
            for k in sorted(keys):
                print(('verified  ' if is_verified(k) else 'needs setup  ') + url(k))
            if not keys:
                print('No authorized channels.')


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
        # Avoid showing subprocess output containing model or account data.
        if isinstance(e, subprocess.SubprocessError):
            print('Login or live verification failed; channel not newly authorized.', file=sys.stderr)
        else:
            print(str(e), file=sys.stderr)
        raise SystemExit(1)
