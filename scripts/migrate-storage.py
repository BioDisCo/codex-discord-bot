#!/usr/bin/env python3
"""One-time native-overlay -> fuse-overlayfs migration for the dedicated service account.

The old store remains unchanged until the operator explicitly finalizes after
live Discord tests. Never run two instances with copies of the same OAuth state.
No Podman system reset, volume pruning, or changes to the sandbox profile.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import tempfile

HOME = Path('/home/codex')
BASE = HOME / 'discord-bot'
RUNTIME = BASE / 'v6'
CONFIG = HOME / '.config/containers/storage.conf'
RECORD = CONFIG.parent / 'codex-discord-storage-migration'
OLD = HOME / '.local/share/containers/storage'
NEW = OLD.with_name('storage-fuse')
LIVE = 'localhost/codex-channel:6'
MATH = 'localhost/codex-discord-math:3.1'
IMAGES = (LIVE, MATH)
SERVICE = 'codex-discord.service'
VOLUME_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z')


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def environment(conf=None):
    env = os.environ.copy()
    for key in ('CONTAINERS_STORAGE_CONF', 'CONTAINER_HOST', 'CONTAINER_CONNECTION',
                'CONTAINERS_CONF', 'STORAGE_DRIVER', 'STORAGE_OPTS'):
        env.pop(key, None)
    if conf is not None:
        env['CONTAINERS_STORAGE_CONF'] = str(conf)
    return env


def command(args, *, conf=None, capture=False, check=True, **kwargs):
    result = subprocess.run([str(x) for x in args], env=environment(conf),
                            cwd=BASE, check=check, text=capture,
                            stdout=subprocess.PIPE if capture else None, **kwargs)
    return result.stdout.strip() if capture else result.returncode


def pod(*args, conf=None, capture=False, **kwargs):
    return command(['podman', *args], conf=conf, capture=capture, **kwargs)


def info(field, conf=None):
    return pod('info', '--format', '{{.Store.' + field + '}}', conf=conf, capture=True)


def graph(conf=None):
    return Path(info('GraphRoot', conf))


def shifting(conf=None):
    data = json.loads(pod('info', '--format', '{{json .Store.GraphStatus}}',
                          conf=conf, capture=True))
    return str(data.get('Supports shifting', '')).lower() == 'true'


def image_id(tag, conf=None):
    return pod('image', 'inspect', '--format', '{{.Id}}', tag, conf=conf, capture=True)


def volumes(conf=None):
    names = pod('volume', 'ls', '-q', conf=conf, capture=True).splitlines()
    require(len(names) == len(set(names)) and all(VOLUME_NAME.fullmatch(v) for v in names),
            'Unexpected volume names; refusing automatic migration.')
    return sorted(names)


def volume_mount(name, root, conf=None):
    data = json.loads(pod('volume', 'inspect', name, conf=conf, capture=True))[0]
    require(data['Driver'] == 'local' and not data.get('Options'),
            f'Volume {name} has a non-default driver or options.')
    path = Path(data['Mountpoint'])
    require(path == root / 'volumes' / name / '_data' and path.resolve() == path,
            f'Unexpected volume path for {name}.')
    return path


def no_containers(conf=None):
    require(not pod('ps', '-a', '--external', '-q', conf=conf, capture=True),
            'Containers or build containers remain; stop them before migrating.')


def no_pending():
    require(not any((BASE / 'pending-turns').glob('*.json')),
            'Unfinished research requests exist. Finish or cancel them before migration.')


def service_active():
    return command(['systemctl', '--user', 'is-active', '--quiet', SERVICE], check=False) == 0


def write_atomic(path, data):
    fd, tmp = tempfile.mkstemp(prefix='.storage-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def storage_config(root, runroot):
    return (f'[storage]\ndriver = "overlay"\ngraphroot = {json.dumps(str(root))}\n'
            f'runroot = {json.dumps(str(runroot))}\n\n[storage.options.overlay]\n'
            'mount_program = "/usr/bin/fuse-overlayfs"\n').encode()


# Compare all regular-file contents, permissions, numeric ownership, mtime,
# symlink targets, hardlink relationships and xattrs inside the same rootless
# user namespace. No secret contents or digests leave the local comparison.
# Refuse sockets/devices/FIFOs, rather than silently lose live state.
COPY_CHECK = r'''
import hashlib, os, shutil, stat, subprocess, sys
from pathlib import Path
src, dst = map(Path, sys.argv[1:])
def manifest(root):
    result = {}
    links = {}
    def visit(path, rel):
        s = path.lstat()
        xattrs = tuple(sorted((k, os.getxattr(path, k, follow_symlinks=False))
                              for k in os.listxattr(path, follow_symlinks=False)))
        value = (s.st_mode, s.st_uid, s.st_gid, s.st_mtime_ns, xattrs)
        if stat.S_ISDIR(s.st_mode):
            result[rel] = value
            for child in sorted(path.iterdir(), key=lambda p:p.name):
                visit(child, rel + '/' + child.name)
        elif stat.S_ISREG(s.st_mode):
            h = hashlib.sha256()
            with path.open('rb') as f:
                for block in iter(lambda: f.read(1024*1024), b''):
                    h.update(block)
            first = links.setdefault((s.st_dev, s.st_ino), rel)
            result[rel] = value + (s.st_size, h.digest(), first)
        elif stat.S_ISLNK(s.st_mode):
            result[rel] = value + (os.readlink(path),)
        else:
            raise RuntimeError('Special file in volume; stop and inspect before migrating.')
    visit(root, '.')
    return result
before = manifest(src)
if any(dst.iterdir()):
    raise RuntimeError('Destination volume is not empty.')
subprocess.run(['/usr/bin/cp', '-a', '--reflink=auto', '--', str(src) + '/.', str(dst)], check=True)
if before != manifest(dst) or before != manifest(src):
    raise RuntimeError('Volume copy differs from original; refusing cutover.')
'''


def copy_volume(name, conf):
    src = volume_mount(name, OLD)
    pod('volume', 'create', name, conf=conf, capture=True)
    dst = volume_mount(name, NEW, conf)
    pod('unshare', '/usr/bin/python3', '-I', '-c', COPY_CHECK, src, dst, conf=conf)
    print('Verified volume:', name, flush=True)


def enrolled():
    data = json.loads((BASE / 'channels.json').read_text())
    keys = []
    for item in data['channels']:
        key = tuple(str(int(item[k])) for k in ('guild', 'channel'))
        require(all(0 < int(v) < 2**64 for v in key), 'Invalid channel ID')
        keys.append(key)
    return sorted(set(keys))


def probe_lean(conf):
    # Same private-procfs, read-only outer container and inner profile as the
    # production installer. Disposable storage only; no OAuth or workspace.
    with tempfile.TemporaryDirectory(prefix='codex-storage-probe-') as tmp:
        config = Path(tmp) / 'config.toml'
        shutil.copyfile(RUNTIME / 'config.toml', config)
        config.chmod(0o600)
        script = '''set -eu
umask 077
printf test >/state/v6-canary
outer=$(readlink /proc/self/ns/pid)
grep -zq '^CODEX_OUTER_PROBE=outer-only$' /proc/$$/environ
unset CODEX_OUTER_PROBE
exec 7</state/v6-canary
exec codex sandbox -P discord-research -- /usr/local/bin/codex-discord-lean-probe "$outer" 7<&-
'''
        out = pod('run', '--rm', '--pull=never', '--userns=keep-id',
                  '--user', f'{os.getuid()}:{os.getgid()}', '--read-only', '--cap-drop=ALL',
                  '--security-opt=no-new-privileges', '--security-opt', 'unmask=/proc/*',
                  '--pid=private', '--network=none', '--http-proxy=false', '--log-driver=none',
                  '--env', 'CODEX_OUTER_PROBE=outer-only',
                  '--tmpfs', '/tmp:rw,nosuid,nodev,size=512m',
                  '--tmpfs', '/state:rw,nosuid,nodev,mode=1777,size=128m',
                  '--tmpfs', '/workspace:rw,nosuid,nodev,mode=1777,size=128m',
                  '--memory=2g', '--cpus=2', '--pids-limit=256',
                  '-v', f'{config}:/state/config.toml:ro,Z', '--entrypoint', '/bin/sh',
                  LIVE, '-ec', script, conf=conf, capture=True, timeout=180)
        require('V6_NATIVE_SHELL_PASS' in out.splitlines(), 'Disposable Lean probe failed.')
        print(out, flush=True)


def validate_new(conf, names, ids):
    require(graph(conf) == NEW and shifting(conf), 'New store lacks dynamic UID shifting.')
    require(set(names) <= set(volumes(conf)), 'A migrated volume is missing.')
    for name in names:
        volume_mount(name, NEW, conf)
    for tag, expected in ids.items():
        require(image_id(tag, conf) == expected, f'Image ID changed: {tag}')


def record_state(data):
    write_atomic(RECORD / 'manifest.json', (json.dumps(data, indent=2) + '\n').encode())


def restore_config(had_config):
    if had_config:
        write_atomic(CONFIG, (RECORD / 'old-storage.conf').read_bytes())
    else:
        CONFIG.unlink(missing_ok=True)


def migrate():
    require(graph() == OLD and OLD.resolve() == OLD and OLD.is_dir(),
            'This migration supports the standard dedicated rootless storage path only.')
    require(not shifting(), 'The current store already supports shifting; no migration needed.')
    require(not RECORD.exists() and not NEW.exists(),
            'Migration state or a destination store already exists. Inspect it before retrying.')
    require(not CONFIG.is_symlink() and (not CONFIG.exists() or CONFIG.is_file()), 'Unexpected storage.conf.')
    require(Path('/usr/bin/fuse-overlayfs').is_file() and os.access('/dev/fuse', os.R_OK | os.W_OK),
            'Install fuse-overlayfs and ensure /dev/fuse is accessible.')
    require(shutil.disk_usage(OLD).free >= 45*1024**3, 'Need at least 45 GiB of free space for staging.')
    require((BASE / 'channels.json').is_file() and not (BASE / '.image-upgrade-incomplete').exists(),
            'Bot is not in a normal installed state.')
    no_pending()
    ids = {tag: image_id(tag) for tag in IMAGES}
    active = service_active()
    had_config = CONFIG.exists()
    CONFIG.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    RECORD.mkdir(mode=0o700)
    if had_config:
        write_atomic(RECORD / 'old-storage.conf', CONFIG.read_bytes())
    conf = RECORD / 'new-storage.conf'
    write_atomic(conf, storage_config(NEW, Path(os.environ['XDG_RUNTIME_DIR']) / 'containers-fuse'))
    data = {'stage': 'copying', 'old': str(OLD), 'new': str(NEW), 'had_config': had_config,
            'was_active': active, 'images': ids, 'volumes': []}
    record_state(data)
    switched = False
    ready = False
    stopped = False
    try:
        command(['systemctl', '--user', 'stop', SERVICE])
        stopped = True
        no_pending()
        no_containers()
        names = volumes()
        data['volumes'] = names
        record_state(data)
        for name in names:
            volume_mount(name, OLD)
        require(graph(conf) == NEW and shifting(conf), 'FUSE store does not support UID shifting on this host.')
        require(not volumes(conf), 'Destination store is not empty.')
        no_containers(conf)
        for tag in IMAGES:
            # Sequential archives; never store copies of volume credentials in /tmp.
            print('Transferring image:', tag, flush=True)
            with tempfile.TemporaryDirectory(prefix='image-', dir=RECORD) as tmp:
                archive = Path(tmp) / 'image.tar'
                pod('save', '--format=docker-archive', '-o', archive, tag)
                pod('load', '-i', archive, conf=conf)
            require(image_id(tag, conf) == ids[tag], f'Image import did not preserve ID: {tag}')
        for name in names:
            copy_volume(name, conf)
        validate_new(conf, names, ids)
        probe_lean(conf)
        # Direct, fixed probes using the copied channel volumes. This checks
        # existence/isolation of OAuth files but does not refresh or read them.
        for key in enrolled():
            required = [f'codex-v6-{key[0]}-{key[1]}-{suffix}' for suffix in ('state','work')]
            require(all(name in names for name in required), 'Enrolled channel volume missing.')
            print('Checking channel isolation:', *key, flush=True)
            output = command([RUNTIME / 'run-channel', 'probe', *key], conf=conf,
                             capture=True, timeout=180)
            require({'AUTH_PRESENT', 'SANDBOX_PASS', 'PASS: private procfs',
                     'PASS: protected state and environment inaccessible'}.issubset(output.splitlines()),
                    'Channel sandbox verification failed.')
            print('PASS: channel state and isolation', flush=True)
        no_containers(conf)
        no_containers()
        no_pending()
        # Cutover only after successful validation of the staged backend.
        data['stage'] = 'verified'
        record_state(data)
        switched = True
        write_atomic(CONFIG, conf.read_bytes())
        validate_new(None, names, ids)
        data['stage'] = 'active'
        record_state(data)
        ready = True
        pod('unshare', '/usr/bin/du', '-sh', NEW, check=False)
        print('Migration verified; new FUSE store selected. Old store retained.', flush=True)
    finally:
        if switched and not ready:
            restore_config(had_config)
            require(graph() == OLD, 'Could not restore the old store; service left stopped.')
            data['stage'] = 'failed'
            record_state(data)
        if stopped and active:
            # No automatic rollback after starting the new service: it may
            # refresh OAuth tokens or update the copied conversation/workspace.
            command(['systemctl', '--user', 'start', SERVICE])
    print('Test both channels in Discord, then finalize to reclaim the old store.', flush=True)


# The exact old storage root is a whole, retired store, never a layer in the
# active store. Check for nested mounts in the rootless mount namespace before
# deleting. Never follow symbolic links, never cross another filesystem.
REMOVE_STORE = r'''
import os, re, subprocess, sys
from pathlib import Path
p = Path(sys.argv[1])
if p.resolve() != p or not p.is_dir() or p.parent != Path('/home/codex/.local/share/containers') or p.name not in ('storage','storage-fuse'):
    raise SystemExit('Unexpected old storage path; refusing deletion.')
for line in Path('/proc/self/mountinfo').read_text().splitlines():
    mount = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1),8)), line.split()[4])
    if mount == str(p) or mount.startswith(str(p) + '/'):
        raise SystemExit('Store still has mounted filesystems; refusing deletion.')
subprocess.run(['/usr/bin/rm', '-rf', '--one-file-system', '--', str(p)], check=True)
if p.exists():
    raise SystemExit('Old store was not completely removed.')
'''


def finalize():
    data = json.loads((RECORD / 'manifest.json').read_text())
    require(data['stage'] == 'active' and data['old'] == str(OLD) and data['new'] == str(NEW),
            'No completed migration to finalize.')
    validate_new(None, data['volumes'], data['images'])
    require(CONFIG.read_bytes() == (RECORD / 'new-storage.conf').read_bytes(),
            'Storage configuration changed since migration.')
    require(OLD.is_dir() and OLD.resolve() == OLD and NEW.resolve() == NEW,
            'Unexpected storage directory.')
    no_pending()
    active = service_active()
    command(['systemctl', '--user', 'stop', SERVICE])
    try:
        no_pending()
        no_containers()
        validate_new(None, data['volumes'], data['images'])
        # Deletion is explicit and only after the user tested the new store.
        # The current storage config continues to point to NEW throughout.
        pod('unshare', '/usr/bin/python3', '-I', '-c', REMOVE_STORE, OLD)
        data['stage'] = 'finalized'
        record_state(data)
        print('Retired native-overlay store removed. Persistent FUSE store retained.', flush=True)
    finally:
        if active:
            command(['systemctl', '--user', 'start', SERVICE])


def discard():
    """Remove a failed staging store only if the original is still selected."""
    data = json.loads((RECORD / 'manifest.json').read_text())
    require(data['stage'] in ('copying', 'failed', 'verified') and graph() == OLD,
            'Staging store is not safely discardable.')
    conf = RECORD / 'new-storage.conf'
    if NEW.exists():
        require(graph(conf) == NEW, 'Unexpected staging storage path.')
        no_containers(conf)
        pod('unshare', '/usr/bin/python3', '-I', '-c', REMOVE_STORE, NEW, conf=conf)
    # Only migration metadata; no volume/archive contents or credentials here.
    shutil.rmtree(RECORD)
    print('Failed staging store discarded; original store unchanged.')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('migrate','finalize','discard'))
    a = p.parse_args()
    require(os.getuid() != 0 and pwd.getpwuid(os.getuid()).pw_name == 'codex' and
            Path.home() == HOME, 'Run only as the dedicated codex service account.')
    require(os.environ.get('XDG_CONFIG_HOME', str(HOME/'.config')) == str(HOME/'.config') and
            os.environ.get('XDG_DATA_HOME', str(HOME/'.local/share')) == str(HOME/'.local/share'),
            'Custom XDG directories are unsupported by this migration.')
    require(os.environ.get('XDG_RUNTIME_DIR') == f'/run/user/{os.getuid()}', 'Missing user runtime directory.')
    os.umask(0o077)
    with (BASE / '.manage.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        {'migrate': migrate, 'finalize': finalize, 'discard': discard}[a.action]()


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print('Storage operation failed:', exc, file=sys.stderr)
        print('Do not delete or reset either store. Inspect the migration state first.', file=sys.stderr)
        raise SystemExit(1)
