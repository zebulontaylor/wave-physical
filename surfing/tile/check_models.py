"""Compare PDK subcircuits with shared BSIM4 cards at the three operating points."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.tile.run import BUILD, CORNERS, SURF, simulate, sweep
from surfing.tile.shared import CACHE, stage
from surfing.tile.trace import read_raw


# Include the weak keeper, large pulse-tree drivers, and stack widths.
SIZES = [(.55, 1.1), (.8, .42), (.95, 1.9), (1.5, 1.5), (2.3, 4.6), (2.4, 4.8),
         (1.35, 1.15), (1.6, 3.2), (1.4, 2.8), (1.3, 1.3), (1, 2), (1, 1)]


def run(corner, original):
    vdd, temp, _, _ = CORNERS[corner]
    dest = BUILD / "models" / corner / ("original" if original else "shared")
    dest.mkdir(parents=True, exist_ok=True)
    circuit = ["SKY130 width sweep", ".option scale=1u klu", f".temp {temp}",
               ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0"]
    if original:
        paths = [CACHE / "lod.spice",
                 *(CACHE / f"sky130_fd_pr__{ch}fet_01v8__{lib}.corner.spice"
                   for lib in (corner, "mismatch") for ch in "np"),
                 SURF / "and.spice"]
        circuit.extend(f'.include "{p}"' for p in paths)
    else:
        stage(dest, corner)
        circuit.extend(['.include "models.spice"', '.include "and.spice"'])
    circuit.extend([f"Vdd vdd 0 {vdd}", f"Vi a 0 pulse(0 {vdd} 100p 30p 30p 500p 2n)",
                    ".save v(a) i(vdd)"])
    for j, (wn, wp) in enumerate(SIZES):
        circuit.extend([f"Xn{j} y{j} a 0 ndev w={wn}", f"Xp{j} y{j} a vdd pdev w={wp}",
                        f"Cy{j} y{j} 0 6f", f".save v(y{j})"])
    circuit.extend([".control", "set num_threads=1", "tran 2p 1400p 0 2p",
                    "write trace.raw all", "quit", ".endc", ".end", ""])
    (dest / "run.sp").write_text("\n".join(circuit))
    simulate(dest)
    return read_raw(dest / "trace.raw", 1400)


def compare(corner):
    time, orig = run(corner, True)
    stamps, shared = run(corner, False)
    outputs = {f"y{j}" for j in range(len(SIZES))}
    if (time != stamps or orig.keys() != shared.keys() or set(orig) != outputs | {"a", "i(vdd)"}
            or any(min(orig[n]) > .1 or max(orig[n]) < 1.2 for n in outputs)):
        raise ValueError(f"incomplete or unaligned {corner} transient")
    errors = {n:max(abs(x-y) for x,y in zip(orig[n],shared[n],strict=True)) for n in orig}
    current = errors.pop("i(vdd)")
    voltage = max(errors.values())
    if voltage > 1e-8 or current > 1e-10:
        raise ValueError(f"{corner} shared model mismatch of {voltage} V or {current} A")
    return dict(points=len(time), max_v=voltage, max_a=current)


if __name__ == "__main__":
    sweep.fetch_models()
    result = {corner: compare(corner) for corner in CORNERS}
    out = BUILD / "models/results.json"
    out.write_text(json.dumps(result, allow_nan=False, indent=2)+"\n")
    print(f"PASS {len(SIZES)} widths per corner, {result}")
