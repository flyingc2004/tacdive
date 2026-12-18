#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec "${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}/cap-agent0-baselines/client-env/bin/python" scripts/session.py status
