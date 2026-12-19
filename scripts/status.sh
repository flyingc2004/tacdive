#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
exec "$TACDIVE_WEB_PYTHON" scripts/session.py status
