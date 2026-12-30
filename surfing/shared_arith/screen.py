"""Compare matched extracted two-cell and shared adders with pulsed SKY130 data."""

import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing import sweep
from surfing.cells.characterize import CORNERS, source
from surfing.layout.deck import shared
from surfing.lean.characterize import transitions
from surfing.pulses.chain import spine
from surfing.tile import run
from surfing.tile.shared import stage
from surfing.tile.trace import edges, events, payload_sha256, read_raw

LIBS = {"pair": SURF/"autocell/tight.spice", "sfa": HERE/"shared.spice",
        "factored": HERE/"factored.spice"}
# Isolated cases give period, data width, assist width, skew and external fF per rail.
CASES = {
    "short": ("tt", 480, 180, 244, 0, 11),
    "wide": ("tt", 640, 260, 320, 0, 11),
    "early": ("tt", 640, 260, 320, 30, 11),
    "light": ("tt", 640, 260, 320, 0, 6),
    "fast": ("ff", 420, 170, 210, 0, 11),
    "slow": ("ss", 2040, 850, 1020, 0, 11),
}
# Distance between active taps, inverter width (µm) and wire load (fF).
LADDERS = {
    "adjacent": (1, .95, 1),
    "spaced": (2, .95, 1),
    "loaded": (2, .80, 4.25),
    "fine": (2, .80, 4.25),
    "heavy": (2, .80, 5),
}
# Pack a0, b0, carry-in, a1, b1 in ascending bit order.
RIPPLE = [0, 31, 11, 20, 18, 3, 7, 7, 16, 19, 0]


def digest(data):
    return sha256(data).hexdigest()


def parts(name, lib, inputs, tap):
    """Expose the dynamic nodes that must recharge before the next word."""
    outs = [name + suffix for suffix in ("st", "sf", "kt", "kf")]
    if lib == "sfa":
        cells = [f"X{name} {inputs} {tap} {' '.join(outs)} vdd sfa"]
        drains = [f"x{name}.{p}" for p in ("gt", "gf", "u0", "u1", "v0", "v1")]
    else:
        cells = [f"X{name}s {inputs} {tap} {name}st {name}sf vdd sxor3",
                 f"X{name}k {inputs} {tap} {name}kt {name}kf vdd smaj"]
        drains = [f"x{name}{p}.g{r}" for p in "sk" for r in "tf"]
    return cells, drains, outs


def circuit(lib, case):
    taps, drive, wire = LADDERS.get(case, (0, None, None))
    if taps:
        corner, period, width, skew, load = "tt", 680, 300, 0, 6
        words = RIPPLE
    else:
        corner, period, width, assist, skew, load = CASES["wide" if case == "no_bias" else case]
        words = transitions(3)
    c = CORNERS[corner]
    times = [(i+1)*period for i in range(len(words))]
    stop = times[-1]+3*period+1
    deck = ["Extracted surfing full adder", ".option scale=1u klu", f".temp {c.temp}",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"', '.include "and.spice"', '.include "cells.spice"',
            f"Vdd vdd 0 {c.volts}"]
    groups = [("lo", "at af bt bf ct cf", "f0", times)]
    if taps:
        # The unused middle shaper still has a load. Only one root drives the taps.
        loads = [2] + [0]*(taps-1) + [2]
        deck += [(SURF/"pulses/chain.spice").read_text(),
                 sweep.source("clk", "clk 0", times, period//2),
                 spine(len(loads), loads=loads, wn=drive, wire=wire)]
        groups.append(("hi", "dt df et ef lokt lokf", f"f{taps}", [t+100*taps for t in times]))
    else:
        # A final assist with a spacer must not fire any rail.
        deck.append(source("f0", [(t, assist) for t in times+[times[-1]+period]], c))
    for j, pin in enumerate("abcde" if taps else "abc"):
        for value, rail in enumerate("ft"):
            start = groups[int(j >= 3)][3]
            seq = [(t+(90 if taps else 0)-(skew if j == i%3 else 0), width)
                   for i, (t, word) in enumerate(zip(start, words, strict=True)) if word >> j & 1 == value]
            deck.append(source(pin+rail, seq, c))
    probes = []
    for name, inputs, tap, _ in groups:
        cells, drains, outs = parts(name, lib, inputs, tap)
        deck.extend(cells)
        deck.extend(f"C{o} {o} 0 {load}f" for o in outs)
        probes.extend([tap, *drains, *outs])
    step = .933 if case == "fine" else c.step
    deck += [".save "+" ".join(f"v({p})" for p in probes), ".control", "set num_threads=1",
             f"tran {step}p {stop}p 0 {step}p", "write trace.raw all", "quit", ".endc", ".end", ""]
    return "\n".join(deck), corner, period, stop, groups, words


def measure(times, v, pins, target, refs, period, supply):
    """Decode every half-supply event before testing slew-independent voltage limits."""
    marks = {pin:edges(times, v[pin], supply/2) for pin in pins}
    if any(len(m["rise_ps"]) != len(m["fall_ps"]) for m in marks.values()):
        return dict(passed=False, error="unterminated pulse")
    pulses = events(pins, marks)
    result = dict(pulses=len(pulses), passed=False)
    if [p[2] for p in pulses] != target:
        return result | {"error":"count or polarity"}
    delay, high, low, quiet, widths = [], [], [], [], []
    prev = 0
    for (rise, width, bit), ref in zip(pulses, refs, strict=True):
        start, end = bisect_left(times, rise), bisect_right(times, rise+width)
        if start <= prev:
            return result | {"error":"overlap"}
        delay.append(rise-ref)
        widths.append(width)
        high.append(max(v[pins[1-bit]][start:end]))
        quiet.append(max(v[pins[bit]][start:end]))
        low.append(min(max(v[p][i] for p in pins) for i in range(prev, start)))
        prev = end
    low.append(max(v[p][-1] for p in pins))
    passed = (min(high) >= .9*supply and max(low) <= .1*supply and max(quiet) < .5*supply
              and max(map(abs, delay)) < period/2)
    return result | dict(passed=passed, min_peak_v=round(min(high), 5), max_gap_v=round(max(low), 5),
                         max_quiet_v=round(max(quiet), 5),
                         delay_ps=[round(f(delay), 3) for f in (min,max)],
                         width_ps=[round(f(widths), 3) for f in (min,max)])


def library(lib, case):
    text = shared(LIBS[lib].read_text())
    if lib == "factored":
        parity = (SURF/"cell_shrink/folded.spice").read_text()
        start = parity.index(".subckt sxor3 ")
        text += shared(parity[start:parity.index(".ends", start)+5])+"\n"
    if case != "no_bias":
        return text
    # Only four NMOS assists change. Data paths, recharge and parasitics stay.
    cells = {"sfa"} if lib == "sfa" else {"smaj", "sxor3"}
    edited = 0
    result = []
    for line in text.splitlines():
        parts = line.split()
        if line.startswith(".subckt"):
            cell = parts[1]
        if line.startswith("M") and cell in cells and parts[2] == "fast" and "nfet" in parts[5]:
            parts[2] = "0"
            line = " ".join(parts)
            edited += 1
        result.append(line)
    if edited != 4:
        raise ValueError("Expected four assist NMOS devices")
    return "\n".join(result)+"\n"


def trial(folder, lib, case):
    deck, corner, period, stop, groups, words = circuit(lib, case)
    supply = CORNERS[corner].volts
    stage(folder, corner)
    (folder/"cells.spice").write_text(library(lib, case))
    (folder/"run.sp").write_text(deck)
    run.simulate(folder)
    t, v = read_raw(folder/"trace.raw", stop)
    rows = {}
    total = [(w & 7).bit_count() for w in words]
    for name, inputs, tap, _ in groups:
        if name == "hi":
            total = [(w >> 3).bit_count() + n//2 for w, n in zip(words, total, strict=True)]
        marks = edges(t, v[tap], supply/2)
        refs, falls = marks["rise_ps"], marks["fall_ps"]
        if len(refs) != len(falls) or len(refs) != len(words)+(len(groups) == 1):
            raise ValueError(f"Missing assist edges at {tap}")
        dr = parts(name, lib, inputs, tap)[1]
        gaps = zip([0, *falls], [*refs, stop], strict=True)
        recharge = min(max(min(v[node][i] for node in dr)
                           for i in range(bisect_left(t, a),bisect_right(t, b))) for a,b in gaps)
        gaps = zip([0, *falls], [*refs, stop], strict=True)
        trough = max(min(v[tap][bisect_left(t, a):bisect_right(t, b)]) for a,b in gaps)
        assist_ok = (min(marks["peak_v"]) >= .9*supply and recharge >= .9*supply
                     and trough <= .1*supply)
        widths = [b-a for a,b in zip(refs, falls, strict=True)]
        row = dict(min_assist_v=min(marks["peak_v"]), max_assist_gap_v=round(trough, 5),
                   assist_width_ps=[round(f(widths), 3) for f in (min,max)],
                   min_recharge_v=round(recharge, 5))
        for kind, key, target in (("sum", "s", [n%2 for n in total]),
                                  ("carry", "k", [n//2 for n in total])):
            row[kind] = measure(t, v, [name+key+r for r in "tf"], target, refs[:len(words)], period, supply)
        row["passed"] = assist_ok and row["sum"]["passed"] and row["carry"]["passed"]
        rows[name] = row
    return dict(passed=all(r["passed"] for r in rows.values()), levels=rows,
                deck_sha256=digest(deck.encode()), samples_sha256=payload_sha256(folder/"trace.raw"),
                cells_sha256=digest((folder/"cells.spice").read_bytes()),
                model_sha256=digest((folder/"models.spice").read_bytes()))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--work", type=Path, required=True)
    args = p.parse_args()
    sweep.fetch_models()
    result = {"library_sha256":{k:digest(v.read_bytes()) for k,v in LIBS.items()},
              "device_sha256":digest((SURF/"and.spice").read_bytes()), "cases":{}}
    with TemporaryDirectory(dir=args.work) as folder:
        for case in (*CASES, "no_bias", *LADDERS):
            row = result["cases"][case] = {}
            for lib in LIBS:
                if lib == "factored" and case not in (*CASES, "adjacent"):
                    continue
                m = row[lib] = trial(Path(folder), lib, case)
                print(case, lib, m["passed"], m["levels"], flush=True)
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False)+"\n")
