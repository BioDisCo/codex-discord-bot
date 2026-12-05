#!/usr/bin/env bash
# Called from the administrator's clean, readable staging directory.
set -euo pipefail
[[ $(id -un) == codex && $(id -u) != 0 ]] || exit 1
SRC=$(cd -- "$(dirname -- "$0")/.." && pwd)
DEST="$HOME/discord-bot"
MODE=${1:?fresh or upgrade}
LEAN=${2:-no}
[[ $(podman info --format '{{.Host.Security.Rootless}}') == true ]] || { echo 'Rootless Podman required.' >&2; exit 1; }
# Test the immutable source before editing the deployed tree.
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$SRC:$SRC/v6" python3 -m unittest discover -s "$SRC/v6" -p 'test_*.py' -q
umask 077
if [[ "$MODE" == fresh ]]; then
    [[ ! -e "$DEST/bot.env" ]] || { echo 'Existing configuration: refusing fresh install.' >&2; exit 1; }
    # Build contexts contain only the source image files, never runtime state.
    podman build --build-arg CODEX_VERSION=0.174.0 -t localhost/codex-discord:local "$SRC/images/codex"
    podman build -t localhost/codex-research-shell:5 "$SRC/images/research"
    image=localhost/codex-research-shell:5
    if [[ "$LEAN" == yes ]]; then
        podman build -t localhost/codex-research-shell-lean:4.36.0 "$SRC/images/lean"
        image=localhost/codex-research-shell-lean:4.36.0
    fi
    podman build --build-arg RESEARCH_IMAGE="$image" -t localhost/codex-channel:6 "$SRC/v6"
    podman build -t localhost/codex-discord-math:3.1 "$SRC/images/math"
    mkdir -p -m 700 "$DEST/v6"
    python3 -m venv "$DEST/.venv"
    "$DEST/.venv/bin/pip" install -r "$SRC/requirements.txt"
    install -m 600 "$SRC/bot.env.example" "$DEST/bot.env"
    printf '{"invokers":"owner","channels":[]}\n' > "$DEST/channels.json"
    install -m 700 "$SRC/images/math/run-math" "$DEST/run-math"
    for f in config.toml appserver.py; do install -m 600 "$SRC/v6/$f" "$DEST/v6/$f"; done
    install -m 700 "$SRC/v6/run-channel" "$DEST/v6/run-channel"
else
    [[ -f "$DEST/channels.json" && -f "$DEST/bot.env" && -x "$DEST/.venv/bin/python" && -x "$DEST/run-math" ]] || { echo 'Existing native v6 setup required.' >&2; exit 1; }
    # A routine bridge upgrade must not replace the attested runtime.
    for f in config.toml appserver.py run-channel; do
        cmp -s "$SRC/v6/$f" "$DEST/v6/$f" || { echo "Local $f differs; refusing to overwrite the verified runtime." >&2; exit 1; }
    done
    podman image exists localhost/codex-channel:6 || { echo 'Channel image missing.' >&2; exit 1; }
    podman image exists localhost/codex-discord-math:3.1 || { echo 'Math image missing.' >&2; exit 1; }
    # Back up only code/configuration; Podman volumes are never copied/deleted.
    backup=$(mktemp -d "$DEST/backup-v6.1-XXXXXXXX")
    mkdir "$backup/v6"
    for f in access.py README.md bot.env; do
        if [[ -f "$DEST/$f" ]]; then cp -p "$DEST/$f" "$backup/$f"; fi
    done
    for f in bot.py math_render.py artifact_export.py channelctl.py manage.py README.md; do
        if [[ -f "$DEST/v6/$f" ]]; then cp -p "$DEST/v6/$f" "$backup/v6/$f"; fi
    done
    unitdir="$HOME/.config/systemd/user"
    if [[ -f "$unitdir/codex-discord.service" ]]; then cp -p "$unitdir/codex-discord.service" "$backup/"; fi
    if [[ -d "$unitdir/codex-discord.service.d" ]]; then cp -a "$unitdir/codex-discord.service.d" "$backup/"; fi
    echo "Private rollback backup: $backup"
    # Stop only now, after tests and compatibility checks. A code upgrade
    # requires one restart; routine access changes do not.
    systemctl --user stop codex-discord.service
    PYTHONPATH="$SRC" python3 - "$DEST" <<'PY'
from pathlib import Path
import sys
import access
base = Path(sys.argv[1])
access.load(base)
p = base / 'bot.env'
lines = p.read_text().splitlines(keepends=True)
p.write_text(''.join(line for line in lines if line.lstrip().split('=',1)[0].strip() not in ('DISCORD_GUILD_ID','DISCORD_CHANNEL_ID')))
p.chmod(0o600)
PY
fi
install -m 600 "$SRC/access.py" "$DEST/access.py"
for f in bot.py math_render.py artifact_export.py channelctl.py manage.py; do install -m 600 "$SRC/v6/$f" "$DEST/v6/$f"; done
install -m 700 "$SRC/v6/cleanup-v6" "$DEST/v6/cleanup-v6"
install -m 600 "$SRC/README.md" "$DEST/README.md"
rm -f -- "$DEST/v6/README.md"
# Consolidate known version-specific unit fragments. Do not remove custom overrides.
unitdir="$HOME/.config/systemd/user"
mkdir -p -m 700 "$unitdir"
install -m 644 "$SRC/scripts/codex-discord.service" "$unitdir/codex-discord.service"
rm -f -- "$unitdir/codex-discord.service.d/research.conf" "$unitdir/codex-discord.service.d/v6.conf"
if [[ -d "$unitdir/codex-discord.service.d" ]]; then rmdir "$unitdir/codex-discord.service.d" 2>/dev/null || true; fi
systemctl --user daemon-reload
echo 'Source and unified service installed. No channel data or OAuth volume deleted.'
