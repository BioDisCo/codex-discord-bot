#!/usr/bin/env bash
# Root-only provisioning of the trusted operator's service-account Runas permission.
set -euo pipefail
[[ $(/usr/bin/id -u) == 0 ]] || { echo 'Root required for operator enrollment.' >&2; exit 1; }
operator=${1:-}
# A direct root installation does not silently authorize any local account.
if [[ -z "$operator" || "$operator" == root ]]; then
    echo 'No non-root operator selected. Run the installer through sudo from the intended administrator account to enroll it.'
    exit 0
fi
# Reject sudoers syntax, unusual filenames, nonexistent users and the service
# account. The caller must already be a trusted host administrator.
[[ "$operator" =~ ^[a-z_][a-z0-9_-]{0,62}$ && "$operator" != codex ]] || { echo 'Invalid operator account.' >&2; exit 1; }
operator_uid=$(/usr/bin/id -u "$operator")
service_uid=$(/usr/bin/id -u codex)
[[ $operator_uid != 0 && $service_uid != 0 && $operator_uid != "$service_uid" ]] || exit 1
[[ -f /usr/local/bin/codex-discord && ! -L /usr/local/bin/codex-discord && $(/usr/bin/stat -c '%u:%g:%a' /usr/local/bin/codex-discord) == 0:0:755 ]] || { echo 'Trusted root-owned launcher missing.' >&2; exit 1; }
# Use a hidden temporary file, skipped by sudoers.d, and validate before an
# atomic rename. Never grant a command run as root or grant SETENV.
rule="/etc/sudoers.d/codex-discord-$operator"
tmp=$(/usr/bin/mktemp /etc/sudoers.d/.codex-discord-XXXXXXXX)
trap '/usr/bin/rm -f -- "$tmp"' EXIT
/usr/bin/chmod 0440 "$tmp"
printf '# Codex Discord Bot operator; target is the unprivileged service account only.\n%s ALL=(codex) NOPASSWD: NOSETENV: /usr/local/bin/codex-discord\n' "$operator" > "$tmp"
/usr/sbin/visudo -cf "$tmp"
/usr/bin/mv -fT -- "$tmp" "$rule"
echo "Enabled codex-discord administration for $operator (run as codex, not root)."
