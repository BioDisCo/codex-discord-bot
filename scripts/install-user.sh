#!/usr/bin/env bash
# Called from the administrator's clean, readable staging directory.
set -euo pipefail
[[ $(id -un) == codex && $(id -u) != 0 ]] || exit 1
SRC=$(cd -- "$(dirname -- "$0")/.." && pwd)
DEST="$HOME/discord-bot"
MODE=${1:?fresh or upgrade}
[[ $# == 1 && ( "$MODE" == fresh || "$MODE" == upgrade ) ]] || exit 2
[[ "$HOME" == /home/codex ]] || exit 1
live_image=localhost/codex-channel:6
candidate=localhost/codex-channel:lean-candidate
upgrade_image=no
was_active=no
stopped=no
# The service can only be restarted after a successful promotion or rollback.
finish() {
    status=$?
    trap - EXIT
    if [[ "$stopped" == yes && "$was_active" == yes ]]; then
        if [[ -e "$DEST/.image-upgrade-incomplete" ]]; then
            echo 'Image upgrade needs repair; leaving service stopped.' >&2
            exit 1
        fi
        systemctl --user start codex-discord.service || exit 1
    fi
    exit "$status"
}
trap finish EXIT
# Select FUSE on a fresh dedicated account, before Podman initializes storage.
# Never change the driver of an existing graphroot in place.
if [[ "$MODE" == fresh ]]; then
    storage_conf="${XDG_CONFIG_HOME:-$HOME/.config}/containers/storage.conf"
    storage_root="${XDG_DATA_HOME:-$HOME/.local/share}/containers/storage"
    if [[ ! -e "$storage_conf" && ! -L "$storage_conf" && ! -e "$storage_root" &&
          -x /usr/bin/fuse-overlayfs && -c /dev/fuse && -r /dev/fuse && -w /dev/fuse ]]; then
        mkdir -p -m 700 "$(dirname "$storage_conf")"
        (umask 077; set -o noclobber; cat > "$storage_conf" <<'STORAGE'
[storage]
driver = "overlay"

[storage.options.overlay]
mount_program = "/usr/bin/fuse-overlayfs"
STORAGE
        )
        echo 'Selected fuse-overlayfs for dynamic rootless UID mapping.'
    fi
fi
previous_candidates=()
[[ $(podman info --format '{{.Host.Security.Rootless}}') == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
# Test the immutable source before editing the deployed tree.
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SRC:$SRC/bridge" python3 -m unittest discover -s "$SRC/tests" -p 'test_*.py' -q
umask 077
if [[ "$MODE" == fresh ]]; then
    [[ ! -e "$DEST/bot.env" ]] || { echo 'Existing configuration: refusing fresh install.' >&2; exit 1; }
    # Build contexts contain only the source image files, never runtime state.
    podman build --build-arg CODEX_VERSION=0.174.0 -t localhost/codex-discord:local "$SRC/images/codex"
    podman build -t localhost/codex-research-shell:5 "$SRC/images/research"
    podman build --build-arg RESEARCH_IMAGE=localhost/codex-research-shell:5 -t localhost/codex-channel-base:6 "$SRC/images/channel"
    bash "$SRC/scripts/lean-image.sh" localhost/codex-channel-base:6 "$live_image"
    podman build -t localhost/codex-discord-math:3.1 "$SRC/images/math"
    mkdir -p -m 700 "$DEST/v6"
    python3 -m venv "$DEST/.venv"
    "$DEST/.venv/bin/pip" install -r "$SRC/requirements.txt"
    install -m 600 "$SRC/bot.env.example" "$DEST/bot.env"
    # Use the same initialization path as the access utility.
    PYTHONPATH="$SRC" PYTHONDONTWRITEBYTECODE=1 python3 - "$DEST" <<'INIT'
from pathlib import Path
import sys
import access
access.change(Path(sys.argv[1]), 'init')
INIT
    install -m 700 "$SRC/images/math/run-math" "$DEST/run-math"
    for f in config.toml appserver.py; do install -m 600 "$SRC/bridge/$f" "$DEST/v6/$f"; done
    install -m 700 "$SRC/bridge/run-channel" "$DEST/v6/run-channel"
else
    [[ -f "$DEST/channels.json" && -f "$DEST/bot.env" && -x "$DEST/.venv/bin/python" && -x "$DEST/run-math" ]] || { echo 'Existing installation is incomplete; refusing to overwrite.' >&2; exit 1; }
    [[ -f /run/codex-v6-egress.ready && $(stat -c %u /run/codex-v6-egress.ready) == 0 ]] && systemctl is-active --quiet codex-v6-egress.service || { echo 'Host egress guard not active. Repair it before upgrading.' >&2; exit 1; }
    [[ ! -e "$DEST/.image-upgrade-incomplete" ]] || { echo 'Incomplete image upgrade; repair it before continuing.' >&2; exit 1; }
    # Serialize updates and channel enrollment. Running conversations are not
    # stopped until the candidate image has built and passed its offline test.
    exec 9>"$DEST/.manage.lock"
    flock -n 9 || { echo 'Another update or channel administration is active.' >&2; exit 1; }
    # A routine upgrade must not replace an unexpectedly modified runtime.
    # Only recognized launcher/profile pairs may be upgraded. The launcher,
    # profile and image switch together and are reverified or rolled back.
    cmp -s "$SRC/bridge/appserver.py" "$DEST/v6/appserver.py" || { echo 'Local appserver.py differs; refusing to overwrite the verified runtime.' >&2; exit 1; }
    if ! cmp -s "$SRC/bridge/config.toml" "$DEST/v6/config.toml" || ! cmp -s "$SRC/bridge/run-channel" "$DEST/v6/run-channel"; then
        old_config=$(sha256sum "$DEST/v6/config.toml" | cut -d' ' -f1)
        old_launcher=$(sha256sum "$DEST/v6/run-channel" | cut -d' ' -f1)
        # Also recognize the exact prior procfs-only profile. The added TeX
        # directory is image-local and read-only.
        if ! { [[ "$old_config" == 3d9930c9e2c8716654d661e6ce4d624635970851cfc03991940e341004557074 &&
                  "$old_launcher" == 671544e40b04c1fbe0669b9fc4a120f0399d8a19b7b33ae1372156f62d8fd744 ]] ||
               [[ "$old_config" == c85b49c865047b5bc801bcfca783d658421b7cc5f813eab77a07bf964cdc039e &&
                  "$old_launcher" == e09d532f5bfe3e2acf5a88c9524a96bf61b008361f59102c3d30d514030cd4c9 ]]; }; then
            echo 'Unrecognized local sandbox configuration or launcher; refusing to overwrite.' >&2
            exit 1
        fi
        upgrade_image=yes
    fi
    podman image exists localhost/codex-channel:6 || { echo 'Channel image missing.' >&2; exit 1; }
    podman image exists localhost/codex-discord-math:3.1 || { echo 'Math image missing.' >&2; exit 1; }
    if [[ "$upgrade_image" == yes || $(podman image inspect --format '{{ index .Labels "io.codex.discord.mathlib" }}' "$live_image") != v4.36.0 ||
          $(podman image inspect --format '{{ index .Labels "io.codex.discord.lean-probe" }}' "$live_image") != 3 ||
          $(podman image inspect --format '{{ index .Labels "io.codex.discord.latex" }}' "$live_image") != 1 ]]; then
        echo 'Building shared research image (Lean/Mathlib and LaTeX); existing service remains online.'
        for transient in "$candidate" localhost/codex-channel:lean-cache; do
            if podman image exists "$transient"; then
                previous_candidates+=("$(podman image inspect --format '{{.Id}}' "$transient")")
            fi
        done
        bash "$SRC/scripts/lean-image.sh" "$live_image" "$candidate"
        upgrade_image=yes
    fi
    # Back up only code/configuration; Podman volumes are never copied/deleted.
    backup=$(mktemp -d "$DEST/backup-XXXXXXXX")
    mkdir "$backup/v6"
    for f in access.py README.md; do
        if [[ -f "$DEST/$f" ]]; then cp -p "$DEST/$f" "$backup/$f"; fi
    done
    for f in bot.py math_render.py artifact_export.py attachment_import.py recovery.py resources.py session_lock.py config.toml run-channel channelctl.py manage.py README.md; do
        if [[ -f "$DEST/v6/$f" ]]; then cp -p "$DEST/v6/$f" "$backup/v6/$f"; fi
    done
    unitdir="$HOME/.config/systemd/user"
    if [[ -f "$unitdir/codex-discord.service" ]]; then cp -p "$unitdir/codex-discord.service" "$backup/"; fi
    if [[ -d "$unitdir/codex-discord.service.d" ]]; then cp -a "$unitdir/codex-discord.service.d" "$backup/"; fi
    echo "Private rollback backup: $backup"
    # Validate access policy before stopping the service. Never rewrite existing
    # credentials or settings during a source update.
    PYTHONPATH="$SRC" PYTHONDONTWRITEBYTECODE=1 python3 - "$DEST" <<'CHECK'
from pathlib import Path
import sys
import access
access.load(Path(sys.argv[1]))
CHECK
    if systemctl --user is-active --quiet codex-discord.service; then was_active=yes; fi
    systemctl --user stop codex-discord.service
    stopped=yes
    if [[ "$upgrade_image" == yes ]]; then
        # Explicit runtime change: renew verification using the existing OAuth
        # volumes, without logging in again or replacing native conversations.
        PYTHONDONTWRITEBYTECODE=1 python3 -B -E "$SRC/scripts/promote-lean.py" "$DEST" "$backup" "$candidate" "$SRC/bridge/channelctl.py"
    fi
fi
install -m 600 "$SRC/access.py" "$DEST/access.py"
for f in bot.py math_render.py artifact_export.py attachment_import.py recovery.py resources.py session_lock.py channelctl.py manage.py; do install -m 600 "$SRC/bridge/$f" "$DEST/v6/$f"; done
install -m 700 "$SRC/bridge/cleanup" "$DEST/v6/cleanup-v6"
install -m 600 "$SRC/README.md" "$DEST/README.md"
install -m 600 "$SRC/SECURITY.md" "$DEST/SECURITY.md"
install -Dm600 "$SRC/docs/operations.md" "$DEST/docs/operations.md"
rm -f -- "$DEST/v6/README.md"
# Install the service. Remove superseded bundled overrides, retaining custom ones.
unitdir="$HOME/.config/systemd/user"
mkdir -p -m 700 "$unitdir"
install -m 644 "$SRC/scripts/codex-discord.service" "$unitdir/codex-discord.service"
rm -f -- "$unitdir/codex-discord.service.d/research.conf" "$unitdir/codex-discord.service.d/v6.conf"
if [[ -d "$unitdir/codex-discord.service.d" ]]; then rmdir "$unitdir/codex-discord.service.d" 2>/dev/null || true; fi
systemctl --user daemon-reload
# All verification/promotion gates have passed. A cleanup failure is harmless
# and must not undo the successful update or stop a working service.
bash "$SRC/scripts/cleanup-images.sh" "${previous_candidates[@]}" || echo 'Image cleanup incomplete; no forced removal attempted.' >&2
echo 'Application installed. No channel data or OAuth volume deleted.'
