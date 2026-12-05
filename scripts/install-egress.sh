#!/usr/bin/env bash
# Run as root from a trusted copy of the archive, not from a bot-writable location.
set -euo pipefail
[[ $(id -u) == 0 ]] || { echo 'Run with sudo.' >&2; exit 1; }
cd /
uid=$(id -u codex)
command -v nft >/dev/null || { echo 'Install nftables first (sudo apt install nftables).'; exit 1; }
# No changes to INPUT or SSH. All rules are scoped to the codex Linux account.
# The dedicated slirp4netns process must use that host UID; verify counters on the host.
install -d -m 755 /etc/codex-v6
cat > /etc/codex-v6/egress.nft <<RULES
table inet codex_v6 {
  chain output {
    type filter hook output priority -5; policy accept;
    meta skuid $uid ip daddr { 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.0.0.0/24, 192.0.2.0/24, 192.88.99.0/24, 192.168.0.0/16, 198.18.0.0/15, 198.51.100.0/24, 203.0.113.0/24, 224.0.0.0/4, 240.0.0.0/4 } counter reject
    meta skuid $uid meta nfproto ipv4 fib daddr type local counter reject
    meta skuid $uid meta nfproto ipv6 counter reject
  }
}
RULES
# Allow the host's local systemd DNS stub only (not arbitrary local services).
# Containers use explicit public DNS; host Discord client may use the stub.
sed -i "/type filter hook output/a\    meta skuid $uid ip daddr { 127.0.0.53, 127.0.0.54 } udp dport 53 accept\n    meta skuid $uid ip daddr { 127.0.0.53, 127.0.0.54 } tcp dport 53 accept" /etc/codex-v6/egress.nft
chmod 644 /etc/codex-v6/egress.nft
cat > /usr/local/sbin/codex-v6-egress <<'SCRIPT'
#!/bin/sh
set -eu
rm -f /run/codex-v6-egress.ready
f=$(mktemp)
trap 'rm -f "$f"' EXIT
if /usr/sbin/nft list table inet codex_v6 >/dev/null 2>&1; then
  echo 'delete table inet codex_v6' > "$f"
fi
cat /etc/codex-v6/egress.nft >> "$f"
/usr/sbin/nft -c -f "$f"
/usr/sbin/nft -f "$f"
install -m 644 /dev/null /run/codex-v6-egress.ready
SCRIPT
chmod 755 /usr/local/sbin/codex-v6-egress
cat > /etc/systemd/system/codex-v6-egress.service <<UNIT
[Unit]
Description=Private-network egress restriction for Codex account
After=nftables.service
Before=user@$uid.service
PartOf=nftables.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/codex-v6-egress
ExecStop=/usr/bin/rm -f /run/codex-v6-egress.ready

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable codex-v6-egress.service
systemctl restart codex-v6-egress.service
nft list table inet codex_v6

# Confirm the actual rootless network backend hits our host UID-based rule.
# TEST-NET is explicitly rejected; a counter increment is more meaningful than
# merely observing that an unroutable address times out.
count_packets() {
  nft -j list chain inet codex_v6 output | python3 -c 'import json,sys; print(sum(e.get("counter",{}).get("packets",0) for item in json.load(sys.stdin)["nftables"] for e in item.get("rule",{}).get("expr",[])))'
}
before=$(count_packets)
if ! sudo -H -u codex env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
    /usr/bin/podman run --rm --pull=never --network=slirp4netns:allow_host_loopback=false,enable_ipv6=false \
    --userns=keep-id --user "$uid:$(id -g codex)" --cap-drop=ALL --security-opt=no-new-privileges \
    --entrypoint /usr/bin/python3 localhost/codex-channel:6 -c 'import socket,sys
try:
    socket.create_connection(("192.0.2.1",443),3).close()
except OSError:
    sys.exit(0)
sys.exit(1)'; then
  systemctl disable --now codex-v6-egress.service
  echo 'Egress probe failed; activation blocked.' >&2; exit 1
fi
after=$(count_packets)
if (( after <= before )); then
  systemctl disable --now codex-v6-egress.service
  echo 'No firewall counter increment from rootless probe. Do not start the bot.' >&2; exit 1
fi
echo 'PASS: rootless Podman traffic matched the host egress rejection rule.'
