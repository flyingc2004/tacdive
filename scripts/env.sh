#!/usr/bin/env bash
# Shared path overrides; the optional .env stays local to this checkout.
TACDIVE_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if [[ -f "$TACDIVE_ROOT/.env" ]]; then
    set -a
    source "$TACDIVE_ROOT/.env"
    set +a
fi
OPENTAC_HOME=${OPENTAC_HOME:-/mnt/data/$(id -un)/opentacbench}
TACDIVE_WEB_PYTHON=${TACDIVE_WEB_PYTHON:-$OPENTAC_HOME/cap-agent0-baselines/client-env/bin/python}
TACDIVE_SIM_ENV=${TACDIVE_SIM_ENV:-$OPENTAC_HOME/conda-envs/UniVTAC}
TACDIVE_CAPX_ROOT=${TACDIVE_CAPX_ROOT:-$OPENTAC_HOME/cap-tac-skillopt}
TACDIVE_ENV_ROOT=${TACDIVE_ENV_ROOT:-$OPENTAC_HOME/OpenTacBench-cross-seed-trace}
TACDIVE_COMPOSABLE_ROOT=${TACDIVE_COMPOSABLE_ROOT:-$OPENTAC_HOME/UniVTAC-composable-tactile-slots}
TACDIVE_COMPOSABLE_TACEX_ROOT=${TACDIVE_COMPOSABLE_TACEX_ROOT:-$TACDIVE_COMPOSABLE_ROOT/third_party/TacEx}
TACDIVE_TACEX_ROOT=${TACDIVE_TACEX_ROOT:-$OPENTAC_HOME/UniVTAC-composable-tactile-slots/third_party/TacEx}
TACDIVE_SERVER_DEPS=${TACDIVE_SERVER_DEPS:-$OPENTAC_HOME/logger2skill-server-http}
