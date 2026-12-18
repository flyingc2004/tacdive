#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
TSC="${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}/kinex-opentacmem/kinex/node_modules/typescript/bin/tsc"
if [[ -f "$TSC" ]]; then exec node "$TSC" -p frontend; fi
exec tsc -p frontend
