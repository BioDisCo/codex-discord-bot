#!/usr/bin/env bash
# Disposable, offline test using the real Codex profile; no channel volumes.
# Usage: probe-lean-image.sh IMAGE CONFIG < images/lean/probe.sh
set -euo pipefail
[[ $(id -u) != 0 && $(id -un) == codex && $# == 2 ]] || exit 1
image=$1
config=$2
[[ -f "$config" ]] || { echo 'Missing sandbox configuration.' >&2; exit 1; }
probe=$(cat)
[[ -n "$probe" ]] || { echo 'Missing fixed probe script.' >&2; exit 1; }
# Copy the config to private scratch space owned by this user, so Podman
# never relabels the actual deployed configuration or root-owned source.
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
install -m 600 "$config" "$stage/config.toml"
# Use a dedicated, disposable state directory. No OAuth or research volumes.
podman run --rm --pull=never --userns=keep-id --user "$(id -u):$(id -g)" \
    --read-only --cap-drop=ALL --security-opt=no-new-privileges --network=none \
    --security-opt 'unmask=/proc/*' --pid=private --env CODEX_OUTER_PROBE=outer-only \
    --tmpfs /tmp:rw,nosuid,nodev,size=512m \
    --tmpfs /state:rw,nosuid,nodev,mode=1777,size=128m \
    --tmpfs /workspace:rw,nosuid,nodev,mode=1777,size=128m \
    --memory=2g --cpus=2 --pids-limit=256 --http-proxy=false --log-driver=none \
    -v "$stage/config.toml:/state/config.toml:ro,Z" \
    --entrypoint /bin/sh "$image" -ec '
        umask 077
        printf "nonsecret test canary\n" >/state/v6-canary
        test -r /state/v6-canary
        outer=$(readlink /proc/self/ns/pid)
        grep -zq "^CODEX_OUTER_PROBE=outer-only$" /proc/$$/environ
        unset CODEX_OUTER_PROBE
        exec 7</state/v6-canary
        codex sandbox -P discord-research -- /bin/sh -ec "$1" sh "$outer" 7<&-
    ' sh "$probe"
