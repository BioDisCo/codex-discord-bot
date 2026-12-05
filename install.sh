#!/usr/bin/env bash
# Administrator entry point. Run only a trusted, reviewed checkout.
set -euo pipefail
[[ $(id -u) == 0 ]] || { echo 'Run sudo bash install.sh' >&2; exit 1; }
SRC=$(cd -- "$(dirname -- "$0")" && pwd)
LEAN=no
case "${1:-}" in '') ;; --with-lean) LEAN=yes ;; *) echo 'Usage: sudo bash install.sh [--with-lean]' >&2; exit 2 ;; esac
if [[ -f /home/codex/discord-bot/v6/appserver.py ]]; then
    MODE=upgrade
    [[ "$LEAN" == no ]] || { echo 'Existing install: --with-lean is for new builds only.' >&2; exit 2; }
    [[ -f /run/codex-v6-egress.ready ]] && systemctl is-active --quiet codex-v6-egress.service || { echo 'Existing egress guard not active. Repair it before upgrading.' >&2; exit 1; }
else
    MODE=fresh
    [[ ! -e /home/codex/discord-bot/bot.env ]] || { echo 'Existing pre-v6 deployment: migrate to v6 first; refusing overwrite.' >&2; exit 1; }
    apt-get update
    apt-get install -y podman slirp4netns uidmap fuse-overlayfs dbus-user-session python3-venv nftables curl git unzip sudo
    if ! id codex >/dev/null 2>&1; then adduser --disabled-password --gecos '' codex; fi
fi
# Must be a dedicated unprivileged account, not a member of elevated groups.
[[ $(id -u codex) != 0 && $(getent passwd codex | cut -d: -f6) == /home/codex ]] || exit 1
for group in sudo wheel docker lxd; do
    if id -nG codex | tr ' ' '\n' | grep -qx "$group"; then echo "Remove codex from privileged group $group before installing." >&2; exit 1; fi
done
chmod 700 /home/codex
loginctl enable-linger codex
uid=$(id -u codex)
systemctl start "user@$uid.service"
# Staging is root-owned. The bot account can read only the source files, not
# the administrator's home directory. No repository-local credentials copied.
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
chmod 755 "$stage"
for path in access.py requirements.txt README.md bot.env.example v6 images scripts; do
    cp -R -- "$SRC/$path" "$stage/"
done
chmod -R a+rX "$stage"
cd /
sudo -H -u codex env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" bash "$stage/scripts/install-user.sh" "$MODE" "$LEAN"
install -m 755 "$stage/scripts/codex-discord" /usr/local/bin/codex-discord
if [[ "$MODE" == fresh ]]; then
    bash "$stage/scripts/install-egress.sh"
    echo 'Fill /home/codex/discord-bot/bot.env as codex, then use sudo codex-discord add CHANNEL_URL.'
    echo 'After verification: sudo systemctl --user --machine=codex@.host enable --now codex-discord.service'
else
    systemctl --user --machine=codex@.host enable --now codex-discord.service
    echo 'Upgrade complete. Use sudo codex-discord list.'
fi
