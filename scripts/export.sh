#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export NODE_PATH="$PWD/.runtime/tools/node_modules${NODE_PATH:+:$NODE_PATH}"
WEBPY="${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}/cap-agent0-baselines/client-env/bin/python"
export FFMPEG="${FFMPEG:-$("$WEBPY" -c 'import imageio_ffmpeg as ff; print(ff.get_ffmpeg_exe())')}"
exec node backend/recorder/export.cjs "$1"
