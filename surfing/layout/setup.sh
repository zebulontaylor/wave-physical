#!/usr/bin/env bash
# Build Magic and the SKY130A rule files under build/surfing/layout.
set -euo pipefail
cd "$(dirname "$0")"/../..
mkdir -p build/surfing/layout
cd build/surfing/layout

magic=c0c9c8f4e1b47137ecb867df328c3bf1b181902c
pdks=196b1cb35212a08ab2c52bf293dd96154a9e8b7d
openram=d555e67fb1c7837b6714127dc089769f729508fc

fetch() {
    local url=$1 output=$2 hash=$3
    if ! echo "$hash  $output" | sha256sum -c --status 2>/dev/null; then
        curl -fsSL --retry 3 "$url" -o "$output"
    fi
    echo "$hash  $output" | sha256sum -c -
}

fetch "https://codeload.github.com/RTimothyEdwards/magic/tar.gz/$magic" magic.tar.gz \
    33a5d100e9a0ae9d81177dc68c8cf626c8c6335a8eaf5f69c8fb356e7605a91e
if [[ ! -x tools/bin/magic || "$(tools/bin/magic --version)" != "8.3.722" ]]; then
    tar xzf magic.tar.gz
    prefix=$PWD/tools
    (
        cd "magic-$magic"
        ./configure --without-x --prefix="$prefix" "${@}"
        make -j1
        make install
    ) >magic-build.log 2>&1
fi
mkdir -p pdk
cd pdk
raw="https://raw.githubusercontent.com/RTimothyEdwards/open_pdks/$pdks"
fetch "$raw/common/preproc.py" preproc.py \
    505a4fcbdbf2fef8935ac6811be78f6bf66c63b647adcebfbdb34ef2fd230784
fetch "$raw/sky130/magic/sky130.tech" sky130.tech \
    7ec05c4eb6d940fa80f0c966fbda0ea3123ea41bfa92af40d243cab0f4ef117a
fetch "$raw/sky130/magic/sky130-cifin.tech" sky130-cifin.tech \
    59120f15ed09fb8266e839ad2f802b95cd682d4407a63f9809f193cf5afbf3b6
fetch "$raw/sky130/magic/sky130-cifout.tech" sky130-cifout.tech \
    25a03476f64da78414f27a86b136532410ea832e649f0a51ba3ab137d252b53f
fetch "$raw/sky130/magic/sky130-drc.tech" sky130-drc.tech \
    4e1189d65d923957df9ec9cfb6069c290187563da3a5d1fd6080a886abf99b73
fetch "$raw/sky130/magic/sky130-extract.tech" sky130-extract.tech \
    28267a7090be9ace22f7d4876fb4fcf285eefeabab805f00e65923ebf31e90e1
for part in '' -cifin -cifout -drc -extract; do
    python3 preproc.py -DTECHNAME=sky130A -DREVISION="${pdks:0:7}" -DMETAL5 -DMIM \
        -DREDISTRIBUTION "sky130$part.tech" "sky130A$part.tech"
done
fetch "https://raw.githubusercontent.com/VLSIDA/OpenRAM/$openram/technology/sky130/tech/sky130.lydrc" \
    openram.lydrc da673f3331aa01b49dc7565c5b00a6bc22b89f3f2029af77997741aec8e4ec5f
sed 's/^threads(4)/threads(1)/;s/^verbose(true)/verbose(false)/' openram.lydrc >sky130.lydrc
