#!/usr/bin/env bash
set -euo pipefail
if (( $# == 0 )); then
    tops=(dot4_pipe dot4_wave sll_pipe sll_wave)
elif [[ $# == 2 && $1 == --design && $2 =~ ^(dot4|sll|parity)$ ]]; then
    tops=("${2}_pipe" "${2}_wave")
elif [[ $# == 2 && $1 == --top && $2 =~ ^([A-Za-z_][A-Za-z0-9_]*_(pipe|wave)|wave_clock(_bridge)?)$ ]]; then
    tops=("$2")
else
    echo "Usage: route/run.sh [--design dot4|sll|parity | --top <module>]" >&2
    exit 2
fi

root=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$root/build"
exec 9>"$root/build/route.lock"
flock 9
build=$(realpath "${WAVE_BUILD_DIR:-$root/build}")
: "${SKY130HD:?Set SKY130HD to OpenROAD/test/sky130hd}"
SKY130HD=$(realpath "$SKY130HD")
export SKY130HD
openroad=$(command -v "${OPENROAD:-openroad}") || {
    echo "Set OPENROAD to the OpenROAD executable." >&2
    exit 1
}
openroad=$(realpath "$openroad")
for top in "${tops[@]}"; do
    mkdir -p "$build/route/$top"
    cd "$build/route/$top"
    # The timing screen only accepts completed routes with a matching input hash.
    rm -f mapped.sha256 timing.json summary.json trial.json equivalence.json routed.v routed.spef
    sha256sum "../../$top/mapped.v" > mapped.sha256.tmp
    # Tcl streams its input. Keep the running job independent of script edits.
    cp "$root/route/route.tcl" route.tcl
    if [[ -n ${WAVE_SEED_ODB:-} ]]; then
        cp "$root/route/incremental.tcl" incremental.tcl
    fi
    echo "Routing $top in $PWD"
    "$openroad" -no_init -exit -threads 4 route.tcl > openroad.log 2>&1 || {
        status=$?
        tail -20 openroad.log >&2
        exit "$status"
    }
    grep '^ROUTE ' openroad.log
    test -s routed.v && test -s routed.spef || exit 1
    sha256sum -c mapped.sha256.tmp
    mv mapped.sha256.tmp mapped.sha256
done
