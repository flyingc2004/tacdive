#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
WEBPY="${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}/cap-agent0-baselines/client-env/bin/python"
exec "$WEBPY" -u scripts/session.py start "$@"
