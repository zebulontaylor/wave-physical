"""Measure data rail pulses at lumped wire-plus-pin loads."""
from argparse import ArgumentParser
from bisect import bisect_left
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing import sweep
from surfing.cells.characterize import CORNERS, output, source
from surfing.drive.resize import strength
from surfing.layout.deck import shared
from surfing.tile.shared import stage
from surfing.tile.trace import edges, read_raw

BUILD = sweep.BUILD / "drive"
CASES = {"sbuf": "0", "sand": "00", "sxor": "00", "smaj": "100"}
PERIOD = {"tt": 1000, "ff": 700, "ss": 3000}
VARIANTS = ("control", "sized", "layout", "layout_sized")
LOADS = (6, 11, 17, 30, 45, 70)
PHASES = (None, None, -30, 60)


def simulate(corner, key, body, signals, stop):
    dest = BUILD / corner
    c = CORNERS[corner]
    deck = [key, ".option scale=1u klu num_threads=1", f".temp {c.temp}",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"', '.include "and.spice"', f"Vdd vdd 0 {c.volts}", *body]
    for i in range(0, len(signals), 20):
        deck.append(".save " + " ".join(f"v({n})" for n in signals[i:i+20]))
    deck += [".control", "set num_threads=1", f"tran {c.step}p {stop}p 0 {c.step}p",
             f"write {key}.raw all", "quit", ".endc", ".end", ""]
    (dest / f"{key}.sp").write_text("\n".join(deck))
    raw = dest / f"{key}.raw"
    log = dest / f"{key}.log"
    raw.unlink(missing_ok=True)
    subprocess.run(["ngspice", "-b", "-n", f"{key}.sp", "-o", log.name], cwd=dest,
                   check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
                        "OMP_THREAD_LIMIT": "1"})
    if any(s in log.read_text().lower() for s in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {log}")
    time, samples = read_raw(raw, stop)
    if samples.keys() != set(signals):
        raise ValueError(f"unexpected traces in {log}")
    raw.unlink()
    return time, samples


def measure(time, signals, volts, when):
    y, quiet = signals[:2]
    e = edges(time, y, volts / 2)
    delay = width = None
    if y[0] < volts / 2 and len(e["rise_ps"]) == len(e["fall_ps"]) == 1:
        delay = round(e["rise_ps"][0] - when, 3)
        width = round(e["fall_ps"][0] - e["rise_ps"][0], 3)
    peak, inactive = max(y)/volts, max(quiet)/volts
    last_bad = max((j for j, (v, q, *h) in enumerate(zip(*signals, strict=True))
                    if max(v, q) > .1*volts or min(h) < .9*volts), default=-1)
    recovery = None
    if 0 <= last_bad < len(time)-1:
        recovery = round(time[last_bad+1] - when, 3)
    valid = (delay is not None and delay > 0 and peak >= .9 and inactive < .5
             and recovery is not None)
    return dict(delay_ps=delay, width_ps=width, peak_fraction=round(peak, 5),
                wrong_peak_fraction=round(inactive, 5), recovery_ps=recovery, valid=valid)


def bench(corner, variant):
    c = CORNERS[corner]
    sized = variant.endswith("sized")
    layout = variant.startswith("layout")
    loads = LOADS[2:] if sized else LOADS
    slot, offset = PERIOD[corner], c.width
    phases = [None if p is None else round(p*c.width/180) for p in PHASES]
    times = [i*slot + offset for i in range(len(phases))]
    body = [source("data", [(t, c.width) for t in times], c),
            source("fast", [(t-p, c.fast) for p, t in zip(phases, times) if p is not None], c)]
    if layout:
        lib = HERE / "sized.spice" if sized else SURF / "layout/rails.spice"
        (BUILD / corner / lib.name).write_text(shared(lib.read_text()))
        body.append(f'.include "{lib.name}"')
    else:
        body.append('.include "../../../../surfing/cells/dual.spice"')
        if variant == "sized":
            body.append('.include "../../../../surfing/drive/strong.spice"')
    names = {}
    for op, bits in CASES.items():
        args = " ".join("data 0" if bit == "1" else "0 data" for bit in bits)
        for j, load in enumerate(loads):
            tag = f"{op}{j}"
            pins = [tag+r for r in "tf"]
            cell = op
            if sized:
                size = strength(load)
                cell = f"{op}_x{size}" if layout else f"drive_{op} strength={size}"
            body.append(f"X{tag} {args} fast {' '.join(pins)} vdd {cell}")
            body.extend(f"C{pin} {pin} 0 {load}f" for pin in pins)
            reset = ("xt_pre", "xf_pre") if layout else ("xt.pre", "xf.pre")
            internal = [f"x{tag}.{n}" for n in ("gt", "gf", *reset)]
            if not output(op, bits):
                pins.reverse()
            names[op, load] = pins + internal
    time, waves = simulate(corner, variant, body, sum(names.values(), []), slot*len(phases)+1)
    rows = []
    for i, phase in enumerate(phases):
        if i == 0:
            continue
        sl = slice(bisect_left(time, i*slot), bisect_left(time, (i+1)*slot))
        for (op, load), pins in names.items():
            values = measure(time[sl], [waves[p][sl] for p in pins], c.volts, times[i])
            rows.append(dict(op=op, bits=CASES[op], load_ff=load, phase_ps=phase, **values))
    return rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--corner", choices=CORNERS, action="append")
    parser.add_argument("--variant", choices=VARIANTS, action="append")
    args = parser.parse_args()
    sweep.fetch_models()
    for c in args.corner or CORNERS:
        stage(BUILD / c, c)
        for variant in args.variant or VARIANTS:
            out = BUILD / c / f"{variant}.json"
            out.unlink(missing_ok=True)
            rows = bench(c, variant)
            out.write_text(json.dumps(rows, indent=2, allow_nan=False)+"\n")
            print(out, sum(row["valid"] for row in rows), len(rows), flush=True)


if __name__ == "__main__":
    main()
