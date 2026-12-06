#!/usr/bin/env python3
"""Switch the verified channel image only while the bridge is stopped.

The caller holds the management lock. Backups and login/workspace volumes are
independent. If live verification fails, restore the previous image and markers.
"""
import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import sys

LIVE = 'localhost/codex-channel:6'
RUNTIME_FILES = {'config.toml': 0o600, 'run-channel': 0o700, 'channelctl.py': 0o600}


def podman(*args):
    return subprocess.check_output(['podman', *args], text=True).strip()


def replace_tag(image_id):
    # Keep both image IDs available: do not remove an image or volume.
    if subprocess.run(['podman', 'image', 'exists', LIVE]).returncode == 0:
        podman('untag', LIVE, LIVE)
    podman('tag', image_id, LIVE)
    if podman('image', 'inspect', '--format', '{{.Id}}', LIVE) != image_id:
        raise RuntimeError('Image tag did not resolve to the requested image')


def promote(dest, backup, candidate, source, load_keys, verify, *, replace=replace_tag, inspect=None):
    if inspect is None:
        inspect = lambda image: podman('image', 'inspect', '--format', '{{.Id}}', image)
    old_id, new_id = inspect(LIVE), inspect(candidate)
    keys = sorted(load_keys())
    runtime = dest / 'v6'
    markers = runtime / 'verified'
    saved = backup / 'verified-before-lean'
    incomplete = dest / '.image-upgrade-incomplete'
    # Preserve the old image with a distinct tag, even if Podman later prunes
    # untagged images. This tag is not used by any running agent.
    if incomplete.exists():
        raise RuntimeError('An earlier image upgrade needs repair; inspect the saved backup.')
    podman('tag', old_id, f'localhost/codex-channel:{backup.name}-pre-lean')
    incomplete.write_text(f'Previous image: {old_id}\nCandidate image: {new_id}\nBackup: {backup}\n')
    moved = False
    created = False
    switching = False
    runtime_changed = False
    try:
        if markers.exists():
            markers.rename(saved)
            moved = True
        # No stale verification records may validate the changed image.
        markers.mkdir(mode=0o700)
        created = True
        switching = True
        replace(new_id)
        # Use the installed runtime and locks, not a second set in the source tree.
        runtime_changed = True
        for name, mode in RUNTIME_FILES.items():
            target = runtime / name
            shutil.copyfile(source.parent / name, target)
            target.chmod(mode)
        for key in keys:
            print('Rechecking channel', *key, flush=True)
            asyncio.run(verify(key))
        incomplete.unlink()
    except BaseException:
        # Keep the incomplete marker if any restoration operation fails. The
        # caller will not start the service in that case.
        print('Lean image verification failed; restoring previous image.', file=sys.stderr, flush=True)
        if switching:
            replace(old_id)
        if created and markers.exists():
            shutil.rmtree(markers)
        if moved:
            saved.rename(markers)
        if runtime_changed:
            for name in RUNTIME_FILES:
                shutil.copy2(backup / 'v6' / name, runtime / name)
        incomplete.unlink()
        raise


def main():
    if os.getuid() == 0 or len(sys.argv) != 5:
        raise SystemExit('Invoke from the unprivileged application installer.')
    dest, backup, candidate, source = map(Path, sys.argv[1:])
    # candidate is an image reference, not a filesystem path.
    candidate = sys.argv[3]
    sys.path[:0] = [str(dest / 'v6'), str(dest)]
    from access import load
    from appserver import is_verified
    # Resolve the staged verifier against the installed launcher and app-server.
    import importlib.util
    spec = importlib.util.spec_from_file_location('new_channel_verifier', source)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.HERE = dest / 'v6'
    def keys():
        return [k for k in load(dest)[1] if is_verified(k)]
    async def verify(key):
        await mod.verify(key)
        if not is_verified(key):
            raise RuntimeError('Channel did not produce a valid verification record')
    promote(dest, backup, candidate, source, keys, verify)


if __name__ == '__main__':
    main()
