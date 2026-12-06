"""Check real procfs and the accessibility of the outer credential boundary.

An optional argument is the actual outer PID namespace, captured by the
launcher before entering Bubblewrap. Never print environment contents or
credential data. The tests are targeted probes, not a proof of containment.
"""
import os
from pathlib import Path
import sys


SENSITIVE_ENV = {b'CODEX_OUTER_PROBE', b'DISCORD_BOT_TOKEN', b'OPENAI_API_KEY', b'SSH_AUTH_SOCK'}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def readlink(path):
    try:
        return os.readlink(path)
    except (FileNotFoundError, PermissionError, ProcessLookupError):
        return None


def check(outer=None):
    require(os.getuid() != 0, 'tool runs as root')
    inner = os.readlink('/proc/self/ns/pid')
    require(os.readlink('/proc/self') == str(os.getpid()), 'procfs is not local to the current PID namespace')
    if outer is not None:
        require(inner != outer, 'outer PID namespace is exposed')
    print('PASS: private procfs' if outer is not None else 'PASS: working procfs', flush=True)
    for path in ('/state/auth.json', '/state/v6-canary'):
        require(not os.access(path, os.R_OK), 'protected file accessible')
    for path in ('/run/podman/podman.sock', '/home/codex/discord-bot/bot.env'):
        require(not os.path.lexists(path), 'host resource exposed')
    require(not (SENSITIVE_ENV & {os.fsencode(k) for k in os.environ}), 'protected environment key inherited')
    for p in Path('/proc').iterdir():
        if not p.name.isdecimal():
            continue
        ns = readlink(p / 'ns/pid')
        if ns is not None:
            require(ns == inner, 'process outside the inner PID namespace is visible')
        for name in ('auth.json', 'v6-canary'):
            require(not os.access(p / 'root/state' / name, os.R_OK), 'protected file accessible through procfs')
        try:
            raw = (p / 'environ').read_bytes()
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            pass
        else:
            require(not (SENSITIVE_ENV & {v.split(b'=', 1)[0] for v in raw.split(b'\0')}), 'protected process environment exposed')
        try:
            fds = list((p / 'fd').iterdir())
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        for fd in fds:
            target = readlink(fd)
            if target is not None:
                require(not target.startswith('/state/'), 'outer state descriptor exposed')
    print('PASS: protected state and environment inaccessible', flush=True)


if __name__ == '__main__':
    try:
        if len(sys.argv) > 2:
            raise RuntimeError('invalid probe arguments')
        check(sys.argv[1] if len(sys.argv) == 2 else None)
    except (RuntimeError, OSError) as exc:
        # Fixed messages only, no tracebacks or contents of environment/files.
        print('FAIL: ' + (str(exc) if isinstance(exc, RuntimeError) else 'procfs probe failed'), file=sys.stderr)
        sys.exit(1)
