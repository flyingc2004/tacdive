#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
source scripts/env.sh
exec "$TACDIVE_WEB_PYTHON" -u scripts/session.py start "$@"
