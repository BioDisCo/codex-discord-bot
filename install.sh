#!/usr/bin/env bash
# Initial host provisioning requires root. Routine updates can run as codex.
# Run only a trusted, reviewed checkout.
set -euo pipefail
SRC=$(cd -- "$(dirname -- "$0")" && pwd)
LEAN=no
case "${1:-}" in '') ;; --with-lean) LEAN=yes ;; *) echo 'Usage: sudo bash install.sh [--with-lean]' >&2; exit 2 ;; esac
# The codex account can update its own bridge and user service without
# touching root-owned firewall rules, packages, or the system CLI.
if [[ $(id -u) != 0 ]]; then
    [[ $(id -un) == codex && "$HOME" == /home/codex ]] || { echo 'For provisioning use sudo bash install.sh; for routine updates run as codex.' >&2; exit 1; }
    [[ "$LEAN" == no && -f "$HOME/discord-bot/v6/appserver.py" ]] || { echo 'Initial provisioning requires the administrator.' >&2; exit 1; }
    [[ -f /run/codex-v6-egress.ready ]] && systemctl is-active --quiet codex-v6-egress.service || { echo 'Existing egress guard not active. Ask the administrator to repair it.' >&2; exit 1; }
    export XDG_RUNTIME_DIR="/run/user/$(id -u)"
    export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
    bash "$SRC/scripts/install-user.sh" upgrade no
    systemctl --user enable --now codex-discord.service
    echo 'Bridge updated. Use codex-discord list. System-level changes require an administrator.'
    exit 0
fi
if [[ -f /home/codex/discord-bot/v6/appserver.py ]]; then
    MODE=upgrade
    [[ "$LEAN" == no ]] || { echo 'Existing install: --with-lean is for new builds only.' >&2; exit 2; }
    [[ -f /run/codex-v6-egress.ready ]] && systemctl is-active --quiet codex-v6-egress.service || { echo 'Existing egress guard not active. Repair it before upgrading.' >&2; exit 1; }
else
    MODE=fresh
    [[ ! -e /home/codex/discord-bot/bot.env ]] || { echo 'Unrecognized existing installation; refusing to overwrite its configuration.' >&2; exit 1; }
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
for path in access.py requirements.txt README.md SECURITY.md docs bot.env.example bridge tests images scripts; do
    cp -R -- "$SRC/$path" "$stage/"
done
chmod -R a+rX "$stage"
cd /
sudo -H -u codex env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" bash "$stage/scripts/install-user.sh" "$MODE" "$LEAN"
install -m 755 "$stage/scripts/codex-discord" /usr/local/bin/codex-discord
if [[ "$MODE" == fresh ]]; then
    bash "$stage/scripts/install-egress.sh"
    echo 'Switch to the codex account, configure bot.env, add a channel and start the bot. See README.md.'
else
    systemctl --user --machine=codex@.host enable --now codex-discord.service
    echo 'Upgrade complete. Use sudo codex-discord list.'
fi
