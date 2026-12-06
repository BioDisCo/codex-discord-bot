#!/usr/bin/env bash
# Administrative one-time operation. Podman and all copies run as codex, not root.
set -euo pipefail
[[ $# == 1 && ( $1 == migrate || $1 == finalize || $1 == discard ) ]] || {
    echo 'Usage: scripts/migrate-storage.sh {migrate|finalize|discard}' >&2; exit 2;
}
src=$(cd -- "$(dirname -- "$0")" && pwd)/migrate-storage.py
if [[ $(id -un) == codex ]]; then
    exec python3 -I "$src" "$1"
fi
uid=$(id -u codex)
(
    cd /
    exec sudo -H -u codex -- /usr/bin/env XDG_RUNTIME_DIR="/run/user/$uid" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" /usr/bin/python3 -I - "$1"
) < "$src"
