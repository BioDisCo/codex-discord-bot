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
if mathlib_id=$(python3 -B "$SRC/scripts/lean_base.py" "$base" "$output" "$version"); then
    echo 'Reusing locally built Lean/Mathlib layers.'
else
    podman build --layers --pull=never --build-arg BASE_IMAGE="$base" --build-arg MATHLIB_VERSION="$version" -t "$output" "$SRC/images/lean"
    mathlib_id=$(podman image inspect --format '{{.Id}}' "$output")
fi
# Give the cached base a distinct local tag so FROM does not depend on image-ID
# parsing, and the previous candidate remains available if a build fails.
cache=localhost/codex-channel:lean-cache
if podman image exists "$cache"; then podman untag "$cache" "$cache"; fi
podman tag "$mathlib_id" "$cache"
# Skip the Debian package installation when this exact TeX package-set
# revision is already present. The final sandbox proof/PDF checks still run.
install_latex=1
if [[ $(podman image inspect --format '{{ index .Labels "io.codex.discord.latex" }}' "$cache") == 1 ]]; then
    install_latex=0
    echo 'Reusing installed LaTeX packages.'
fi
# Preserve the large dependency base, but commit only one final overlay.
# Intermediate image caching on tiny COPY/RUN steps is particularly costly
# for large rootless images. Do not squash the existing parent layers.
podman build --layers=false --pull=never --build-arg BASE_IMAGE="$cache" \
    --build-arg INSTALL_LATEX="$install_latex" \
    -f "$SRC/images/lean/Probe.Containerfile" -t "$output" "$SRC/images/lean"
# Verify the actual installed helper using the same offline profile, without
# executing any channel code or changing the running service.
echo 'Checking Lean within the Codex sandbox (no real channel data)...'
bash "$SRC/scripts/probe-lean-image.sh" "$output" "$SRC/bridge/config.toml" <<'PROBE'
exec /usr/local/bin/codex-discord-lean-probe "$1"
PROBE
