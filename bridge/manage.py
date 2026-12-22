#!/usr/bin/env python3
"""Local channel administration. Never run from a Discord message."""
import argparse
import asyncio
import fcntl
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(BASE))
from access import change, load, parse_url
from appserver import ENV, is_verified, verified_path
from channelctl import verify
from recovery import Journal
from resources import report
from session_lock import for_reauth


def run_channel(action, key, *, capture=False):
    return subprocess.run([str(HERE / 'run-channel'), action, *map(str, key)],
                          env=ENV, cwd=HERE, capture_output=capture, text=True,
                          check=False)


def require_terminal():
    if not sys.stdin.isatty():
        raise RuntimeError('Interactive device login needed. Run this command in an interactive terminal.')


def device_login(key):
    verified_path(key).unlink(missing_ok=True)
    if run_channel('login', key).returncode:
        raise RuntimeError('Device login failed.')


def verify_channel(key):
    asyncio.run(verify(key))
    if not is_verified(key):
        raise RuntimeError('Verification record missing.')


def add_channel(key):
    # Do not publish an allowlist change until the channel has authenticated
    # and passed its independent live verification. Existing active, verified
    # sessions are not touched.
    if not is_verified(key):
        status = run_channel('status', key, capture=True)
        if status.returncode != 0 or 'Logged in using ChatGPT' not in ((status.stdout or '') + (status.stderr or '')):
            require_terminal()
            device_login(key)
        verify_channel(key)
    change(BASE, 'add', key)
    print('Authorized and verified:', url(key))


def url(key):
    return f'https://discord.com/channels/{key[0]}/{key[1]}'


def reauthenticate(target):
    # The caller holds .manage.lock. Never add, remove, or rewrite policy
    # during a login, even if a channel needs a new verification record.
    _, enrolled = load(BASE)
    if target is not None and target not in enrolled:
        raise ValueError('Channel is not enrolled. Check codex-discord list.')
    keys = sorted(enrolled) if target is None else [target]
    if not keys:
        print('No authorized channels.')
        return
    require_terminal()
    failed = []
    for i, key in enumerate(keys, 1):
        print(f'[{i}/{len(keys)}] Signing in again for {url(key)}', flush=True)
        stage = 'Could not reserve the channel. Retry when it is idle.'
        try:
            with for_reauth(BASE, key):
                # Cached status and a valid sandbox fingerprint can both
                # outlive a revoked refresh token. Always force device login.
                stage = 'Device login failed.'
                device_login(key)
                stage = 'Live verification failed.'
                verify_channel(key)
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
            # Never include raw provider errors, prompts or captured output.
            print(f'{url(key)} — {stage}', file=sys.stderr)
            failed.append(key)
        else:
            if Journal(BASE).path(key).is_file():
                print('Saved request found. Check !status in Discord and use !resume if paused.')
    if failed:
        retries = '\n'.join(f'  codex-discord reauth {url(key)}' for key in failed)
        raise RuntimeError(f'{len(failed)} of {len(keys)} channels need attention. Retry individually\n{retries}')
    print(f'Channels reauthenticated and verified: {len(keys)}')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, prog='codex-discord')
    sub = p.add_subparsers(dest='action', required=True)
    for name in ('add', 'remove'):
        sp = sub.add_parser(name, help='Authenticate, verify and allow a discussion' if name == 'add' else 'Revoke access; preserve workspace and login')
        sp.add_argument('url')
    reauth = sub.add_parser('reauth', allow_abbrev=False, help='Sign in again and verify enrolled channels')
    target = reauth.add_mutually_exclusive_group(required=True)
    target.add_argument('url', nargs='?', metavar='URL')
    target.add_argument('--all', action='store_true', help='Sign in to each enrolled channel in turn')
    sub.add_parser('list', help='List channels and verification status')
    s = sub.add_parser('invokers', help='Configure who can invoke Codex')
    s.add_argument('mode', choices=('owner','all'))
    resources = sub.add_parser('resources', help='Show host and channel resource usage')
    resources.add_argument('--disk', action='store_true', help='Measure persistent volume sizes')
    a = p.parse_args(argv)
    os.umask(0o077)
    if a.action == 'resources':
        report(BASE, ENV, disk=a.disk)
        return
    # Serialize administrative operations without holding the short-lived
    # access file lock during OAuth or model calls.
    with (BASE / '.manage.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if a.action == 'add':
            add_channel(parse_url(a.url))
        elif a.action == 'reauth':
            reauthenticate(None if a.all else parse_url(a.url))
        elif a.action == 'remove':
            k = parse_url(a.url)
            change(BASE, 'remove', k)
            Journal(BASE).remove(k)
            print('Revoked:', url(k), '(workspace and login kept; running work will be stopped)')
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
    except KeyboardInterrupt:
        print('Interrupted. Check codex-discord list for channels that need setup.', file=sys.stderr)
        raise SystemExit(130)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
        # Avoid showing subprocess output containing model or account data.
        if isinstance(e, subprocess.SubprocessError):
            print('Login or live verification failed; channel not newly authorized.', file=sys.stderr)
        else:
            print(str(e), file=sys.stderr)
        raise SystemExit(1)
