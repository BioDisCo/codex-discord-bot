#!/usr/bin/env bash
# One-time host provisioning (root) or application update (unprivileged).
# Run only a trusted, reviewed checkout.
set -euo pipefail
SRC=$(cd -- "$(dirname -- "$0")" && pwd)
[[ $# == 0 ]] || { echo 'Usage: ./install.sh (updates), sudo bash install.sh (host setup)' >&2; exit 2; }
if [[ $(id -u) != 0 ]]; then
    command -v codex-discord >/dev/null && codex-discord help | grep -q '^  update ' || {
        echo 'Run sudo bash install.sh once to provision the host/update launcher.' >&2; exit 1;
    }
    # Only committed, reviewed source is sent across the service-account boundary.
    cd "$SRC"
    git diff --quiet HEAD -- || { echo 'Commit or discard tracked changes before installing.' >&2; exit 1; }
    git archive --format=tar HEAD | codex-discord update
    exit
fi
OPERATOR=${SUDO_USER:-}
if [[ -f /home/codex/discord-bot/v6/appserver.py ]]; then
    MODE=upgrade
    [[ -f /run/codex-v6-egress.ready ]] && systemctl is-active --quiet codex-v6-egress.service || { echo 'Existing egress guard not active. Repair it before upgrading.' >&2; exit 1; }
else
    MODE=fresh
    [[ ! -e /home/codex/discord-bot/bot.env ]] || { echo 'Unrecognized existing installation; refusing to overwrite its configuration.' >&2; exit 1; }
    apt-get update
    apt-get install -y podman slirp4netns uidmap fuse-overlayfs dbus-user-session python3-venv nftables curl git unzip sudo nano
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
sudo -H -u codex env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" bash "$stage/scripts/install-user.sh" "$MODE"
install -d -o root -g root -m 755 /usr/local/lib/codex-discord
install -o root -g root -m 755 "$stage/scripts/update-user.py" /usr/local/lib/codex-discord/update-user.py
install -o root -g root -m 755 "$stage/scripts/codex-discord" /usr/local/bin/codex-discord
if [[ "$MODE" == fresh ]]; then
    bash "$stage/scripts/install-egress.sh"
fi
# Enroll the operator after the service update so a delegation error does not
# leave a previously working service stopped.
bash "$stage/scripts/install-delegation.sh" "$OPERATOR"
if [[ "$MODE" == fresh ]]; then
    echo 'Configure bot.env, add a channel, and run codex-discord start. See README.md.'
else
    echo 'Upgrade complete. Use codex-discord list.'
fi
