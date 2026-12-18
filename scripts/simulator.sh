#!/usr/bin/env bash
# Internal entry point, invoked only by the local supervisor.
set -euo pipefail
umask 077
ROOT=$(cd "$(dirname "$0")/.." && pwd)
export VISION_RUNTIME=${1:?session directory}
PORT=${2:?port}
SEED=${3:?seed}
test -s "$VISION_RUNTIME/internal.key"
D="${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}"
SIM=$D/conda-envs/UniVTAC
O=$D/OpenTacBench-cross-seed-trace
U=$D/UniVTAC-composable-tactile-slots
cd "$D/cap-tac-skillopt"
GPU=${4:?physical GPU index}
[[ "$GPU" =~ ^[0-7]$ ]] || { echo "Unsupported GPU $GPU" >&2; exit 1; }
UUID=$(nvidia-smi -i "$GPU" --query-gpu=uuid --format=csv,noheader)
[[ "$UUID" =~ ^GPU-[a-fA-F0-9-]+$ ]] || { echo "GPU $GPU unavailable" >&2; exit 1; }
printf '%s\n' "$UUID" > "$VISION_RUNTIME/gpu.uuid"
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy PYTHONHOME
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
export CUDA_VISIBLE_DEVICES="$UUID" CAPX_GPU="$GPU" CAPX_RENDER_GPU="$GPU" EGL_DEVICE_ID="$GPU"
export CAPX_LOGGER2SKILL=1 HEADLESS=1 LIVESTREAM=0 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
export UNIVTAC_ROOT="$O" VITAFORGE_ROOT="$O" CAPX_TACEX_RUNTIME_ROOT="$U/third_party/TacEx"
export UNIVTAC_RECORD=0 UNIVTAC_RECORD_DIR="$VISION_RUNTIME/recordings" UNIVTAC_FRAMES_DIR="$VISION_RUNTIME/frames"
export CAPX_TACEX_RUNTIME_REPORT="$VISION_RUNTIME/tacex.json"
export UNIVTAC_SERVER_URL="http://127.0.0.1:$PORT"
export UNIVTAC_ACTION_LOG="$VISION_RUNTIME/actions.private" UNIVTAC_CALIBRATION_LOG="$VISION_RUNTIME/calibration.private"
export PYTHONPATH="$PWD:$D/logger2skill-server-http" CUDA_HOME="$SIM" TMPDIR="$VISION_RUNTIME/tmp"
export LD_LIBRARY_PATH="$SIM/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export XDG_CACHE_HOME="$VISION_RUNTIME/cache" CUDA_CACHE_PATH="$VISION_RUNTIME/cuda-cache"
export OMNI_USER_CACHE_PATH="$VISION_RUNTIME/kit-cache" OMNI_USER_DATA_PATH="$VISION_RUNTIME/kit-data" OMNI_USER_LOG_PATH="$VISION_RUNTIME/kit-log"
mkdir -p "$TMPDIR" "$XDG_CACHE_HOME" "$CUDA_CACHE_PATH" "$OMNI_USER_CACHE_PATH" "$OMNI_USER_DATA_PATH" "$OMNI_USER_LOG_PATH"
echo "$$" > "$VISION_RUNTIME/sim.pid"
exec "$SIM/bin/python" "$ROOT/simulator/launch.py" --task weight_classify \
    --port "$PORT" --host 127.0.0.1 --headless --device cuda:0 --seed "$SEED" --no-watchdog
