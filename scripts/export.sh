#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export NODE_PATH="$PWD/.runtime/tools/node_modules${NODE_PATH:+:$NODE_PATH}"
source scripts/env.sh
export FFMPEG="${FFMPEG:-$("$TACDIVE_WEB_PYTHON" -c 'import imageio_ffmpeg as ff; print(ff.get_ffmpeg_exe())')}"
exec node backend/recorder/export.cjs "$1"
