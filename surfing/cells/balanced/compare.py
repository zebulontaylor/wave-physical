"""Compare the three-branch majority, a common footer and the extracted cell."""

from argparse import ArgumentParser
from hashlib import sha256
from itertools import groupby, product
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from characterize import CORNERS, measure, source, sweep

BUILD = sweep.BUILD / "cells" / "balanced"
PERIOD = {"tt": 1000, "ff": 700, "ss": 3000}
HOP = {"tt": 85, "ff": 55, "ss": 250}
PHASE = {"off": None, "lead": -0.125, "near": 0, "on": 0.4}
BASE = HERE.parent / "dual.spice"
LAYOUT = HERE.parents[1] / "layout/rails.spice"
SIZED = HERE.parent / "sizing/sized.spice"
VARIANTS = ("base", "extracted", "narrow", "extracted_footer", "matched", "resized")


def library(variant):
    """Keep the original subcircuit names so the same graph can use either family."""
    if variant == "extracted":
        return LAYOUT.read_text()
    if variant == "extracted_footer":
        return LAYOUT.read_text() + "\n" + LAYOUT.with_name("majority.spice").read_text()
    original = BASE.read_text()
    if variant == "base":
        return original
    if variant == "resized":
        # Keep the first-generation buffer as the load while changing the
        # majority output driver. The new srail defaults match the old one.
        sized = SIZED.read_text()
        rail = sized[:sized.index(".subckt sized_pair")]
        pair = original[original.index(".subckt spair "):original.index(".subckt sxor ")]
        return rail + pair + original[original.index(".subckt sbuf "):] + sized[sized.index(".subckt mpair "):]
    footer = (HERE / "majority.spice").read_text()
    if variant == "matched":
        footer = footer.replace("yt yf vdd\n", "yt yf vdd fo=1\n")
        footer = footer.replace("vdd 0 ndev w=1.1", "vdd 0 ndev w={fo==1 ? 0.95 : 1.5}")
    elif variant != "narrow":
        raise ValueError(variant)
    start = original.index(".subckt smaj ")
    end = original.index(".ends", start) + len(".ends")
    return original[:start]+footer+original[end:]


def simulate(variant, corner, fanout, fine=False):
    c, period, hop = CORNERS[corner], PERIOD[corner], HOP[corner]
    pins = ("at", "af", "bt", "bf", "ct", "cf", "fast", "next")
    events = {name: [] for name in pins}
    trials = list(product(map("".join, product("01", repeat=3)), ("prime", *PHASE)))
    for j, (bits, point) in enumerate(trials):
        when = j*period + period//3
        for i, b in enumerate(bits):
            events[pins[2*i+(b == "0")]].append((when, c.width))
        phase = PHASE.get(point)
        if phase is not None:
            fast = when - round(phase*c.fast)
            events["fast"].append((fast, c.fast))
            events["next"].append((fast+hop, c.fast))
    drives = "\n".join(source(name, times, c) for name, times in events.items())
    sinks = []
    for i in range(fanout):
        sinks.append(f"Xs{i} yt yf next t{i} f{i} vdd sbuf\nCt{i} t{i} 0 6f\nCf{i} f{i} 0 6f")
    loads = "\n".join(sinks)
    stem = f"{variant}_{corner}_{fanout}" + ("_fine" if fine else "")
    step = c.step/4 if fine else c.step
    log = BUILD / f"{stem}.log"
    raw = BUILD / f"{stem}.dat"
    raw.unlink(missing_ok=True)
    sep = "_" if variant.startswith("extracted") else "."
    cell = "smaj_footer" if variant == "extracted_footer" else "smaj"
    if variant in ("matched", "resized"):
        cell += f" fo={fanout}"
    end = len(trials)*period+1
    deck = f"""Loaded majority {stem}
.option scale=1u
.temp {c.temp}
.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0
.include "../../models/lod.spice"
.include "../../models/sky130_fd_pr__nfet_01v8__{corner}.corner.spice"
.include "../../models/sky130_fd_pr__pfet_01v8__{corner}.corner.spice"
.include "../../models/sky130_fd_pr__nfet_01v8__mismatch.corner.spice"
.include "../../models/sky130_fd_pr__pfet_01v8__mismatch.corner.spice"
.include "../../../../surfing/and.spice"
.include "{variant}.spice"
Vdd vdd 0 {c.volts}
{drives}
Xcell at af bt bf ct cf fast yt yf vdd {cell}
Ct yt 0 1f
Cf yf 0 1f
{loads}
.control
set num_threads=1
set wr_singlescale
set numdgt=11
tran {step}p {end}p 0 {step}p
wrdata {raw.name} v(yt) v(yf) v(xcell.gt) v(xcell.gf) v(xcell.xt{sep}pre) v(xcell.xf{sep}pre) v(t0) v(f0)
quit
.endc
.end
"""
    (BUILD / f"{stem}.sp").write_text(deck)
    subprocess.run(["ngspice", "-n", "-b", f"{stem}.sp", "-o", log.name], cwd=BUILD,
                   check=True, stdout=subprocess.DEVNULL)
    if any(s in log.read_text().lower() for s in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {log}")
    data = []
    with raw.open() as stream:
        rows = (list(map(float, line.split())) for line in stream)
        for i, group in groupby(rows, lambda r: min(int(r[0]*1e12//period), len(trials)-1)):
            bits, point = trials[i]
            high = bits.count("1") >= 2
            origin = i*period + period//3
            samples = list(group)
            y = measure([r[:7] for r in samples], high, origin, c)
            # Sinks are identical. Observe one copy, without imposing its internal reset.
            receiver = [[t, a, b, *([c.volts]*4)] for t, *_, a, b in samples]
            z = measure(receiver, high, origin, c)
            data.append((bits, point, y, z))
        if len(data) != len(trials) or abs(samples[-1][0]*1e12-end) > 0.001:
            raise ValueError(f"truncated transient in {raw}")
    raw.unlink()
    return data


def summary(rows):
    invalid = [(b, p) for b, p, y, z in rows if not y or not z]
    used = [r for r in rows if r[1] != "prime" and r[2]]
    return {
        "failures": invalid,
        "delay_ps": {p: [r[2][0] if r[2] else None for r in rows if r[1] == p] for p in PHASE},
        "max_wrong_fraction": max(y[3] for _, _, y, _ in used),
        "min_width_ps": min(y[1] for _, _, y, _ in used),
        "max_width_ps": max(y[1] for _, _, y, _ in used),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("variants", nargs="*", default=VARIANTS)
    args = parser.parse_args()
    sweep.fetch_models()
    BUILD.mkdir(parents=True, exist_ok=True)
    for variant in args.variants:
        netlist = library(variant)
        (BUILD / f"{variant}.spice").write_text(netlist)
        result = {"variant": variant, "library_sha256": sha256(netlist.encode()).hexdigest(),
                  "period_ps": PERIOD, "sink_hop_ps": HOP, "phase_fraction": PHASE, "cases": {}}
        for corner, fanout in product(CORNERS, (1, 2)):
            data = summary(simulate(variant, corner, fanout))
            result["cases"][f"{corner}_{fanout}"] = data
            d = data["delay_ps"]
            print(variant, corner, fanout, "off", d["off"], "on", d["on"],
                  "failures", data["failures"], flush=True)
        # The SS two-sink margin is smaller than a nominal timestep.
        if variant == "resized":
            result["ss_2_fine"] = summary(simulate(variant, "ss", 2, fine=True))
        (BUILD / f"{variant}.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
