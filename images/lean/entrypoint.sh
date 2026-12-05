#!/bin/sh
set -eu
export LEAN_PATH="$(cat /opt/research-lean-path)${LEAN_PATH:+:$LEAN_PATH}"
lean_bin=$(cat /opt/research-lean-bin)
export PATH="$(dirname "$lean_bin"):$PATH"
# Warnings as errors by default. Exit status alone does not certify proofs;
# arbitrary shell access can invoke other binaries or set Lean options.
exec "$lean_bin" -DwarningAsError=true "$@"
