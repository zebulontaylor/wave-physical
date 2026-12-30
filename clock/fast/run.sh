#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
if (( $# != 1 )) || [[ ! $1 =~ ^[a-zA-Z0-9_][a-zA-Z0-9_-]*$ ]]; then
    echo "Usage: clock/fast/run.sh fresh_build_name" >&2
    exit 2
fi
export WAVE_BUILD_DIR="$PWD/build/clock/$1"
export WAVE_CORE_UM=100 WAVE_CLOCK_PORT=tile_clk WAVE_LAUNCH_STAGES=0
mkdir -p build/clock
mkdir "$WAVE_BUILD_DIR"
python3 -B clock/fast/fast.py --map
route/run.sh --top bridge_fast_wave
python3 -B clock/fast/fast.py
