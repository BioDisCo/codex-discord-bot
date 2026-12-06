#!/bin/sh
set -eu
case "${0##*/}" in
  lake)
    lake_bin=$(cat /opt/research-lake-bin)
    export PATH="$(dirname "$lake_bin"):$PATH"
    exec "$lake_bin" "$@"
    ;;
  lean)
    export LEAN_PATH="${LEAN_PATH:+$LEAN_PATH:}$(cat /opt/research-lean-path)"
    lean_bin=$(cat /opt/research-lean-bin)
    export PATH="$(dirname "$lean_bin"):$PATH"
    # Warnings as errors by default; exit status alone is not a proof audit.
    exec "$lean_bin" -DwarningAsError=true "$@"
    ;;
  *) exit 2 ;;
esac
