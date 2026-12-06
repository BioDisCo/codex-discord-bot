#!/bin/sh
# Run INSIDE the existing Codex permission profile. No real credentials are read.
set -eu
export PATH=/usr/local/bin:/usr/bin:/bin HOME=/workspace TMPDIR=/tmp
unset LEAN_PATH LEAN_SRC_PATH LEAN_SYSROOT LD_LIBRARY_PATH LD_PRELOAD LD_ORIGIN_PATH
/usr/bin/python3 -I /usr/local/lib/codex-discord-isolation-probe.py "$@"
test ! -w /usr/local
test ! -w /opt
umask 077
d=$(mktemp -d /workspace/lean_probe_XXXXXXXX)
cleanup() {
    cd /workspace
    rm -f -- "$d/Probe.lean"
    rmdir -- "$d" || :
}
trap cleanup EXIT
cd "$d"
printf '%s\n' 'Checking Lean version...'
/usr/local/bin/lean --version
printf '%s\n' 'Checking Lean system root...'
lean_bin=$(cat /opt/research-lean-bin)
expected_prefix=${lean_bin%/bin/lean}
actual_prefix=$(/usr/local/bin/lean --print-prefix)
printf '%s\n' "$actual_prefix"
test "$actual_prefix" = "$expected_prefix"
printf '%s\n' 'Checking Lake version...'
/usr/local/bin/lake --version
printf '%s\n' 'import Mathlib.Data.Nat.Basic' 'example (n : ℕ) : n + 0 = n := Nat.add_zero n' > Probe.lean
printf '%s\n' 'Checking a cached Mathlib proof inside the sandbox...'
/usr/local/bin/lean Probe.lean
# Require a real PDF build under the same permissions before promotion.
/usr/bin/timeout --kill-after=5s 120s /usr/local/bin/codex-discord-latex-probe
printf '%s\n' 'V6_NATIVE_SHELL_PASS'
