#!/usr/bin/env bash
# This script only runs as the dedicated rootless service account.
# Usage: lean-image.sh BASE_IMAGE CANDIDATE_IMAGE
set -euo pipefail
[[ $(id -u) != 0 && $(id -un) == codex ]] || exit 1
[[ $# == 2 ]] || exit 2
SRC=$(cd -- "$(dirname -- "$0")/.." && pwd)
base=$1
output=$2
version=v4.36.0
# A successful previous build may have been rolled back at live verification.
# Preserve its expensive immutable Mathlib layers if they extend this base.
# Both images are locally built and controlled by the service account.
if mathlib_id=$(python3 - "$base" "$output" "$version" <<'PY'
import json, subprocess, sys
base, candidate, version = sys.argv[1:]
def inspect(name):
    p = subprocess.run(['podman', 'image', 'inspect', name], text=True, capture_output=True)
    if p.returncode:
        return None
    return json.loads(p.stdout)[0]
def pinned(img):
    return img and (img.get('Labels') or {}).get('io.codex.discord.mathlib') == version
b = inspect(base)
if pinned(b):
    print(b['Id']); sys.exit(0)
c = inspect(candidate)
if b and pinned(c):
    layers = (b.get('RootFS') or {}).get('Layers') or []
    extended = (c.get('RootFS') or {}).get('Layers') or []
    if layers and len(extended) > len(layers) and extended[:len(layers)] == layers:
        print(c['Id']); sys.exit(0)
sys.exit(1)
PY
); then
    echo 'Reusing locally built Lean/Mathlib layers.'
else
    podman build --layers --pull=never --build-arg BASE_IMAGE="$base" --build-arg MATHLIB_VERSION="$version" -t "$output" "$SRC/images/lean"
    mathlib_id=$(podman image inspect --format '{{.Id}}' "$output")
fi
# Run inside the exact Codex profile, with disposable state and no credentials.
# Print the actual compiler diagnostics rather than asking a model to interpret them.
echo 'Checking Lean within the Codex sandbox (no real channel data)...'
bash "$SRC/scripts/probe-lean-image.sh" "$mathlib_id" "$SRC/bridge/config.toml" < "$SRC/images/lean/probe.sh"
# Give the cached base a distinct local tag so FROM does not depend on image-ID
# parsing, and the previous candidate remains available if a build fails.
cache=localhost/codex-channel:lean-cache
if podman image exists "$cache"; then podman untag "$cache" "$cache"; fi
podman tag "$mathlib_id" "$cache"
# Add only the immutable native-tool probe. Never redownload the Mathlib cache
# just to update this helper.
podman build --layers --pull=never --build-arg BASE_IMAGE="$cache" \
    -f "$SRC/images/lean/Probe.Containerfile" -t "$output" "$SRC/images/lean"
# Verify the actual installed helper using the same offline profile, without
# executing any channel code or changing the running service.
bash "$SRC/scripts/probe-lean-image.sh" "$output" "$SRC/bridge/config.toml" <<'PROBE'
exec /usr/local/bin/codex-discord-lean-probe
PROBE
