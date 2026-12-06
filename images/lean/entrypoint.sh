#!/bin/sh
set -eu
# Run the pinned native binaries with their real procfs and normal ELF paths.
# Direct Lean invocations include the shared Mathlib cache; Lake manages its
# own project dependencies. No LD_PRELOAD or executable-path shim is needed.
lean_bin=$(cat /opt/research-lean-bin)
lake_bin=$(cat /opt/research-lake-bin)
export PATH="${lean_bin%/lean}:$PATH"
case "${0##*/}" in
  lake) exec "$lake_bin" "$@" ;;
  lean)
    export LEAN_PATH="${LEAN_PATH:+$LEAN_PATH:}$(cat /opt/research-lean-path)"
    exec "$lean_bin" -DwarningAsError=true "$@" ;;
  *) exit 2 ;;
esac
