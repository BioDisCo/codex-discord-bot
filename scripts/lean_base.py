"""Select a compatible locally built dependency base, never a remote image."""
import json
import subprocess
import sys


def label(image, name):
    return ((image or {}).get('Labels') or {}).get(name)


def extends(base, candidate):
    layers = ((base or {}).get('RootFS') or {}).get('Layers') or []
    other = ((candidate or {}).get('RootFS') or {}).get('Layers') or []
    return bool(layers and len(other) > len(layers) and other[:len(layers)] == layers)


def select(base, candidate, version):
    def pinned(image):
        return label(image, 'io.codex.discord.mathlib') == version

    def latex(image):
        return label(image, 'io.codex.discord.latex') == '1'

    # Prefer the live image if it already contains both dependency sets.
    if pinned(base) and latex(base):
        return base
    # A previous build can have completed before failing its sandbox probe.
    # Reuse its dependencies only if it descends from the exact selected base.
    # It must still be rebuilt with the current launchers and pass all probes.
    if pinned(candidate) and extends(base, candidate) and (latex(candidate) or not pinned(base)):
        return candidate
    if pinned(base):
        return base
    return None


def inspect(name):
    p = subprocess.run(['podman', 'image', 'inspect', name], text=True, capture_output=True)
    if p.returncode:
        return None
    return json.loads(p.stdout)[0]


if __name__ == '__main__':
    base, candidate, version = sys.argv[1:]
    result = select(inspect(base), inspect(candidate), version)
    if result is None:
        sys.exit(1)
    print(result['Id'])
