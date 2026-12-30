#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
: "${SKY130HD:?Set SKY130HD to OpenROAD/test/sky130hd}"
if (( $# > 1 )) || [[ ! ${1:-default} =~ ^[a-zA-Z0-9_][a-zA-Z0-9_-]*$ ]]; then
    echo "Usage: clock/run.sh [fresh_build_name]" >&2
    exit 2
fi
export WAVE_BUILD_DIR="$PWD/build/clock/${1:-default}"
export WAVE_CORE_UM=100
export WAVE_LAUNCH_STAGES=0
mkdir -p build/clock
mkdir "$WAVE_BUILD_DIR"
python3 -B clock/report.py --map
WAVE_CLOCK_PORT=ref_clk route/run.sh --top wave_clock
WAVE_CLOCK_PORT=tile_clk route/run.sh --top wave_clock_bridge
python3 -B clock/report.py
