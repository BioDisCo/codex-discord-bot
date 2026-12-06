"""Read-only host-side resource report. No conversation or credential contents."""
import os
from pathlib import Path
import re
import shutil
import subprocess

from access import load
from recovery import Journal

# Match only our own named containers/volumes. Keep existing runtime names so
# deployment does not recreate volumes or invalidate channel verification.
CONTAINER = re.compile(r'codex-v6-([1-9][0-9]{0,19})-([1-9][0-9]{0,19})\Z')
VOLUME = re.compile(r'(codex-v6-[1-9][0-9]{0,19}-[1-9][0-9]{0,19})-(work|state)\Z')


def container_key(name):
    match = CONTAINER.fullmatch(name)
    if match:
        k = tuple(map(int, match.groups()))
        if all(v < 2**64 for v in k):
            return k
    return None


def run(args, env, timeout=15):
    try:
        result = subprocess.run(args, env=env, capture_output=True, text=True,
                                check=False, timeout=timeout, errors='replace')
    except (OSError, subprocess.TimeoutExpired):
        return None
    # Do not print stderr, which could contain local paths or sensitive data.
    return result.stdout.strip() if result.returncode == 0 else None


def size(value):
    if value is None:
        return 'unavailable'
    n = float(value)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'):
        if n < 1024 or unit == 'PiB':
            return f'{n:.1f} {unit}'
        n /= 1024


def memory():
    try:
        data = {}
        for line in Path('/proc/meminfo').read_text().splitlines():
            match = re.fullmatch(r'(MemTotal|MemAvailable):\s+([0-9]+)\s+kB', line)
            if match:
                data[match[1]] = int(match[2]) * 1024
        return data.get('MemAvailable'), data.get('MemTotal')
    except OSError:
        return None, None


def filesystem(path):
    try:
        usage = shutil.disk_usage(path)
        return f'{size(usage.free)} free / {size(usage.total)} total'
    except OSError:
        return 'unavailable'


def volume_size(name, env):
    # The name originates from Podman, and is constrained before use. The
    # mount point comes from local Podman, never from Discord/model text.
    match = VOLUME.fullmatch(name)
    if not match or not container_key(match[1]):
        return None
    mount = run(['podman', 'volume', 'inspect', '--format', '{{.Mountpoint}}', name], env)
    if not mount or '\n' in mount or not os.path.isabs(mount):
        return None
    # du does not follow symlinks by default. Count allocated blocks rather
    # than apparent file size (sparse files), without reading file contents.
    raw = run(['du', '-sx', '-B1', '--', mount], env, timeout=30)
    if raw is not None:
        amount = raw.split('\t', 1)[0]
        if re.fullmatch(r'[0-9]{1,30}', amount):
            return int(amount)
    return None


def report(base, env, *, disk=False):
    _, allowed = load(base)
    pending = set(Journal(base).keys())
    available, total = memory()
    print(f'Host: {os.cpu_count() or "unknown"} logical CPUs; RAM {size(available)} available / {size(total)} total')
    print('Service filesystem:', filesystem(base))
    graph = run(['podman', 'info', '--format', '{{.Store.GraphRoot}}'], env)
    if graph and os.path.isabs(graph) and '\n' not in graph:
        print('Podman storage filesystem:', filesystem(graph))
    else:
        print('Podman storage filesystem: unavailable')
    mathlib = run(['podman', 'image', 'inspect', '--format',
                   '{{ index .Labels "io.codex.discord.mathlib" }}',
                   'localhost/codex-channel:6'], env)
    if mathlib is None:
        print('Shared Mathlib image: unavailable')
    elif re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+(?:-rc[0-9]+)?', mathlib):
        print(f'Shared Mathlib image: {mathlib} (image label, not a live proof check)')
    else:
        print('Shared Mathlib image: no recognized Mathlib version label')
    latex = run(['podman', 'image', 'inspect', '--format',
                 '{{ index .Labels "io.codex.discord.latex" }}',
                 'localhost/codex-channel:6'], env)
    if latex == '1':
        print('Shared LaTeX toolchain: installed (image label, not a live PDF check)')
    elif latex is None:
        print('Shared LaTeX toolchain: unavailable')
    else:
        print('Shared LaTeX toolchain: no recognized installation label')
    print(f'Enrolled discussions: {len(allowed)}; unfinished saved requests: {len(pending & allowed)}')
    raw = run(['podman', 'ps', '--filter', 'label=io.codex.discord.v6=1', '--format', '{{.Names}}'], env)
    if raw is None:
        print('Running containers: unavailable')
    else:
        names = sorted({n for n in raw.splitlines() if container_key(n) is not None})
        print(f'Running channel containers: {len(names)}')
        if names:
            # Explicit list is essential: an empty argument list would show
            # unrelated containers. Podman may report unavailable CPU/PID data.
            stats = run(['podman', 'stats', '--no-stream', '--format',
                         'table {{.Name}} {{.CPUPerc}} {{.MemUsage}} {{.PIDs}}', *names], env)
            print(stats if stats else 'Live container statistics unavailable (a container may have stopped).')
    if not disk:
        print('Use codex-discord resources --disk for per-discussion persistent storage.')
        return
    raw = run(['podman', 'volume', 'ls', '--format', '{{.Name}}'], env)
    if raw is None:
        print('Persistent volume sizes: unavailable')
        return
    volumes = {}
    for name in sorted(set(raw.splitlines())):
        match = VOLUME.fullmatch(name)
        k = container_key(match[1]) if match else None
        if k is not None:
            volumes.setdefault(k, {})[match[2]] = volume_size(name, env)
    print('Persistent volume usage (allocated disk blocks; includes revoked discussions):')
    for k, amounts in sorted(volumes.items()):
        status = 'enrolled' if k in allowed else 'not enrolled'
        parts = [f'{part}: {size(amounts[part]) if part in amounts else "absent"}' for part in ('work', 'state')]
        print(f'  https://discord.com/channels/{k[0]}/{k[1]} ({status})  ' + '; '.join(parts))
    if not volumes:
        print('  No channel volumes.')
    print('Shared images and other storage are not included in per-discussion sizes.')
