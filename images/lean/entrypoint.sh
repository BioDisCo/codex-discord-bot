#!/bin/sh
set -eu
# Use the actual installed toolchain, not elan's executable proxies. The Linux
# loader's $ORIGIN resolution can fail when Codex deliberately hides /proc.
lean_bin=$(cat /opt/research-lean-bin)
lake_bin=$(cat /opt/research-lake-bin)
LEAN_SYSROOT=${lean_bin%/bin/lean}
export LEAN_SYSROOT
export PATH="$LEAN_SYSROOT/bin:$PATH"
export LD_LIBRARY_PATH="$LEAN_SYSROOT/lib/lean:$LEAN_SYSROOT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
# Lean and libuv may also need the executable's own pathname. When procfs is
# masked, the compatibility library supplies only that pathname from AT_EXECFN.
# It does not expose procfs, change privileges or load into the Codex process.
if [ ! -e /proc/self/exe ]; then
    export LD_PRELOAD="/usr/local/lib/codex-discord-lean-exepath.so${LD_PRELOAD:+:$LD_PRELOAD}"
fi
case "${0##*/}" in
  lake)
    exec "$lake_bin" "$@"
    ;;
  lean)
    export LEAN_PATH="${LEAN_PATH:+$LEAN_PATH:}$(cat /opt/research-lean-path)"
    # Warnings as errors by default; exit status alone is not a proof audit.
    exec "$lean_bin" -DwarningAsError=true "$@"
    ;;
  *) exit 2 ;;
esac
