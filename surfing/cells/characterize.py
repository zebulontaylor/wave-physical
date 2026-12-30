"""Measure active and inactive rails of the pulsed cells with SKY130 transistors."""

from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby, product
import json
from math import ceil, isfinite
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import sweep

BUILD = sweep.BUILD / "cells"
ARITY = {"sxor": 2, "sand": 2, "sbuf": 1, "smaj": 3}


@dataclass(frozen=True)
class Corner:
    volts: float
    temp: int
    width: int
    fast: int
    slew: int
    step: float


# Edge durations and widths are in ps. Avoid exact multiples of the timestep
# at PWL breakpoints, which can force a final step below ngspice's floor.
CORNERS = {
    "tt": Corner(1.80, 25, 180, 244, 80, 3.731),
    "ff": Corner(1.95, -40, 120, 158, 55, 2.451),
    "ss": Corner(1.40, -40, 530, 759, 250, 10.871),
}
PHASE_PCT = (-70, -50, -40, -35, -30, -25, -20, -15, -10, -5, 0, 10, 25,
             40, 55, 70, 80, 85, 90, 95, 100, 105, 110, 120, 140, 155)


def output(op, bits):
    ones = bits.count("1")
    return {"sxor": ones == 1, "sand": ones == 2, "sbuf": ones == 1, "smaj": ones >= 2}[op]


@dataclass(frozen=True)
class Trial:
    bits: str
    kind: str
    phase: int | None
    width: int
    early: int = -1
    skew: int = 0


def stimuli(op, c):
    for bits in map("".join, product("01", repeat=ARITY[op])):
        yield Trial(bits, "prime", None, c.width)
        yield Trial(bits, "off", None, c.width)
        for p in PHASE_PCT:
            yield Trial(bits, "phase", round(p*c.fast/100), c.width)
        phase = -round(c.width/6)
        # Move each member of the enabling pair earlier in turn. In a
        # unanimous majority, two unchanged inputs already enable the gate.
        if op != "sbuf" and not (op == "smaj" and len(set(bits)) == 1):
            for i, value in enumerate(bits):
                if op != "smaj" or int(value) == output(op, bits):
                    for j in range(1, 11):
                        yield Trial(bits, "overlap", phase, c.width, i, round(j*c.width/10))
        for pct in (50, 75, 100, 125, 150, 200, 250):
            yield Trial(bits, "width", phase, round(c.width*pct/100))


def source(pin, events, c):
    if not events:
        return f"V{pin} {pin} 0 0"
    lines = [f"V{pin} {pin} 0 PWL(0 0"]
    for when, width in events:
        a = when - c.slew/2
        b = a + width
        lines.append(f"+ {a}p 0 {a+c.slew}p {c.volts} {b}p {c.volts} {b+c.slew}p 0")
    return "\n".join(lines) + ")"


def simulate(corner, op, load, trials, slot, offset):
    c = CORNERS[corner]
    names = [p+s for p in "abc"[:ARITY[op]] for s in "tf"] + ["fast"]
    events = {name: [] for name in names}
    for i, trial in enumerate(trials):
        arrival = i*slot + offset
        for j, b in enumerate(trial.bits):
            pin = names[2*j + (b == "0")]
            events[pin].append((arrival - (trial.skew if trial.early == j else 0), trial.width))
        if trial.phase is not None:
            events["fast"].append((arrival - trial.phase, c.fast))
    signals = "\n".join(source(name, seq, c) for name, seq in events.items())
    stem = f"{corner}_{op}_{load}ff"
    deck = BUILD / f"{stem}.sp"
    log = BUILD / f"{stem}.log"
    data = BUILD / f"{stem}.dat"
    data.unlink(missing_ok=True)
    end = slot*len(trials)+1
    deck.write_text(f"""Dual-rail {op}, {corner}, {load} fF
.option scale=1u
.temp {c.temp}
.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0
.include "../models/lod.spice"
.include "../models/sky130_fd_pr__nfet_01v8__{corner}.corner.spice"
.include "../models/sky130_fd_pr__pfet_01v8__{corner}.corner.spice"
.include "../models/sky130_fd_pr__nfet_01v8__mismatch.corner.spice"
.include "../models/sky130_fd_pr__pfet_01v8__mismatch.corner.spice"
.include "../../../surfing/and.spice"
.include "../../../surfing/cells/dual.spice"
Vdd vdd 0 {c.volts}
{signals}
Xcell {" ".join(names)} yt yf vdd {op}
Ct yt 0 {load}f
Cf yf 0 {load}f
.control
set num_threads=1
set wr_singlescale
set numdgt=11
tran {c.step}p {end}p 0 {c.step}p
wrdata {data.name} v(yt) v(yf) v(xcell.gt) v(xcell.gf) v(xcell.xt.pre) v(xcell.xf.pre)
quit
.endc
.end
""")
    subprocess.run(["ngspice", "-n", "-b", deck.name, "-o", log.name], cwd=BUILD,
                   check=True, stdout=subprocess.DEVNULL)
    if any(s in log.read_text().lower() for s in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {log}")
    with data.open() as stream:
        rows = (list(map(float, line.split())) for line in stream)
        seen = 0
        for i, group in groupby(rows, lambda r: min(int(r[0]*1e12//slot), len(trials)-1)):
            if i != seen:
                raise ValueError(f"missing samples in {data}")
            samples = list(group)
            if len(samples[-1]) != 7 or not all(all(map(isfinite, r)) for r in samples):
                raise ValueError(f"invalid samples in {data}")
            yield measure(samples, output(op, trials[i].bits), i*slot + offset, c)
            seen += 1
        if seen != len(trials) or abs(samples[-1][0]*1e12-end) > 0.001:
            raise ValueError(f"truncated transient in {data}")
    data.unlink()


def measure(samples, true, arrival, c):
    """A valid event crosses half-supply twice on exactly the intended rail."""
    y, other = (1, 2) if true else (2, 1)
    half = c.volts/2
    edges = []
    peak = quiet = recovery = 0
    last = samples[0]
    for row in samples:
        v = row[y]
        peak = max(peak, v)
        quiet = max(quiet, row[other])
        if (v >= half) != (last[y] >= half):
            t = last[0] + (half-last[y])*(row[0]-last[0])/(v-last[y])
            edges.append(t*1e12-arrival)
        if max(row[1:3]) > c.volts*0.1 or min(row[3:]) < c.volts*0.9:
            recovery = row[0]*1e12-arrival+c.step
        last = row
    valid = (len(edges) == 2 and 0 < edges[0] < edges[1] and peak >= 0.9*c.volts
             and quiet < half and recovery < last[0]*1e12-arrival)
    if not valid:
        return None
    return (round(edges[0], 3), round(edges[1]-edges[0], 3),
            ceil(recovery), round(quiet/c.volts, 4))


def characterize(corner, op, fanout):
    c = CORNERS[corner]
    slot, offset = 7*c.width, 3*c.width
    trials = list(stimuli(op, c))
    load = 1 + 5*fanout
    values = simulate(corner, op, load, trials, slot, offset)
    rows = []
    for bits, group in groupby(zip(trials, values, strict=True), lambda pair: pair[0].bits):
        cell = dict(op=op, pattern=bits, fanout=fanout, load_ff=load,
                    phase_ps=[], delay_ps=[], width_ps=[], width_test_ps=[], width_pass=[])
        recovery = quiet = 0
        overlap = {}
        for trial, result in group:
            if trial.kind == "overlap":
                overlap.setdefault(trial.early, []).append((trial.width-trial.skew, bool(result)))
            elif trial.kind == "width":
                cell["width_test_ps"].append(trial.width)
                cell["width_pass"].append(bool(result))
            elif result is None:
                raise ValueError(f"invalid {corner} {op} {load} fF pulse for {trial}")
            elif trial.kind == "off":
                cell["unassisted_ps"], cell["unassisted_width_ps"] = result[:2]
            elif trial.kind == "phase":
                cell["phase_ps"].append(trial.phase)
                cell["delay_ps"].append(result[0])
                cell["width_ps"].append(result[1])
                recovery = max(recovery, result[2])
                quiet = max(quiet, result[3])
        # Only count a passing overlap if every wider tested overlap passed.
        required = []
        for cases in overlap.values():
            last = c.width
            for width, valid in cases:
                if not valid:
                    break
                last = width
            required.append(last)
        cell["min_overlap_ps"] = max(required, default=0)
        cell["recovery_ps"] = recovery
        cell["wrong_peak_fraction"] = quiet
        rows.append(cell)
    if op == "smaj":
        for row in rows:
            if len(set(row["pattern"])) == 1:
                row["min_overlap_ps"] = max(x["min_overlap_ps"] for x in rows)
    return rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--corner", choices=CORNERS, action="append")
    args = parser.parse_args()
    sweep.fetch_models()
    BUILD.mkdir(parents=True, exist_ok=True)
    version = subprocess.check_output(["ngspice", "-v"], text=True)
    for corner in args.corner or CORNERS:
        c = CORNERS[corner]
        result = {
            "corner": corner, "supply_v": c.volts, "temperature_c": c.temp,
            "input_width_ps": c.width, "fast_width_ps": c.fast,
            "slew_ps": c.slew, "step_ps": c.step, "model_revision": sweep.REV,
            "simulator": next(line.split()[1] for line in version.splitlines() if "ngspice-" in line),
            "source_sha256": {name: sha256((HERE / name).read_bytes()).hexdigest()
                              for name in ("dual.spice", "../and.spice", "../models.sha256",
                                           "../sweep.py", "characterize.py")},
            "cells": [],
        }
        for op, fanout in product(ARITY, (1, 2)):
            result["cells"].extend(characterize(corner, op, fanout))
            print(f"{corner} {op} fanout {fanout}", flush=True)
        dest = BUILD / f"{corner}.json"
        dest.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
        print(dest)


if __name__ == "__main__":
    main()
