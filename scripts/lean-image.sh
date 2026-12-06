#!/usr/bin/env bash
# This script only runs as the dedicated rootless service account.
# Usage: lean-image.sh BASE_IMAGE CANDIDATE_IMAGE
set -euo pipefail
[[ $(id -u) != 0 && $(id -un) == codex ]] || exit 1
[[ $# == 2 ]] || exit 2
SRC=$(cd -- "$(dirname -- "$0")/.." && pwd)
# Keep a single image shared by all discussions. Pin the version rather than
# silently updating Lean every time the application is deployed.
podman build --pull=never --build-arg BASE_IMAGE="$1" --build-arg MATHLIB_VERSION=v4.36.0 -t "$2" "$SRC/images/lean"
# Test in a disposable container with no state/workspace mounts or networking.
# This tests the actual cached library and executable under the ordinary UID.
podman run --rm --pull=never --userns=keep-id --user "$(id -u):$(id -g)" \
    --read-only --cap-drop=ALL --security-opt=no-new-privileges --network=none \
    --tmpfs /tmp:rw,nosuid,nodev,size=512m --memory=2g --cpus=2 --pids-limit=256 \
    --entrypoint /bin/sh "$2" -ec '
      export HOME=/tmp
      cd /tmp
      lean --version
      lake --version
      printf "%s\n" "import Mathlib.Data.Nat.Basic" "example (n : ℕ) : n + 0 = n := Nat.add_zero n" > Probe.lean
      lean Probe.lean
      echo MATHLIB_PASS
    '
