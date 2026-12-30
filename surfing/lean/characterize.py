"""Stress both data rails through all ordered input transitions in ngspice."""

import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.cells.characterize import CORNERS, source
from surfing.lean import family
from surfing.tile import run
from surfing.tile.trace import edges, events, read_raw, payload_sha256

ARITY = {"sbuf":1, "sand":2, "sxor":2, "smaj":3, "sxor3":3}
PERIOD = {"tt":480, "ff":320, "ss":1440}


def transitions(arity):
    """Walk the complete directed graph once, including each self-transition."""
    q = 1 << arity
    unused = [list(range(q)) for _ in range(q)]
    stack, result = [0], []
    while stack:
        moves = unused[stack[-1]]
        if moves:
            stack.append(moves.pop())
        else:
            result.append(stack.pop())
    return result[::-1]


def expected(op, word):
    if op == "sand":
        return int(word == 3)
    if op == "smaj":
        return int(word.bit_count() >= 2)
    return word.bit_count() % 2


def create(op, corner, load, phase=0, skew=0, period=None, width=None):
    c = CORNERS[corner]
    p = period or PERIOD[corner]
    words = transitions(ARITY[op])
    starts = [p*(i+1) for i in range(len(words))]
    names = [pin+rail for pin in "abc"[:ARITY[op]] for rail in "tf"]
    arrivals = {name:[] for name in names+["fast"]}
    for i, (word, at) in enumerate(zip(words, starts, strict=True)):
        if phase is not None:
            arrivals["fast"].append((at-phase, c.fast))
        for j in range(ARITY[op]):
            rail = names[2*j+1-(word >> j & 1)]
            arrivals[rail].append((at-(skew if j == i % ARITY[op] else 0), width or c.width))
    # A final tap without data must not create a half-supply pulse.
    if phase is not None:
        arrivals["fast"].append((starts[-1]+p-phase, c.fast))
    stop = starts[-1]+2*p+1
    lines = [f"Lean {op} ordered transitions", ".option scale=1u klu", f".temp {c.temp}",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', '.include "and.spice"', '.include "dual.spice"',
             '.include "keeper.spice"', f"Vdd vdd 0 {c.volts}"]
    lines += [source(name, seq, c) for name, seq in arrivals.items()]
    lines += [f"Xcell {' '.join(names)} fast yt yf vdd {op}", f"Ct yt 0 {load}f", f"Cf yf 0 {load}f",
              ".save v(yt) v(yf) v(xcell.gt) v(xcell.gf) v(fast) i(vdd)",
              ".control", "set num_threads=1", f"tran {c.step}p {stop}p 0 {c.step}p",
              "write trace.raw all", "quit", ".endc", ".end", ""]
    return "\n".join(lines), starts, words, stop


def check(op, corner, starts, words, t, v):
    supply = CORNERS[corner].volts
    marks = {pin:edges(t, v[pin], supply/2) for pin in ["yt", "yf"]}
    pulses = events(["yt", "yf"], marks)
    target = [expected(op,w) for w in words]
    limits = dict(observed=[p[2] for p in pulses],
                  min_v=round(min(min(v[pin]) for pin in marks),5),
                  max_v=round(max(max(v[pin]) for pin in marks),5))
    if limits["observed"] != target:
        return dict(passed=False, reason="pulse count or polarity", pulse_count=len(pulses), **limits)
    delays, duration, highs, quiet, gaps, precharge = [], [], [], [], [], []
    previous = 0
    for (start, width, value), at in zip(pulses, starts, strict=True):
        a, b = bisect_left(t, start), bisect_right(t, start+width)
        if previous >= a:
            return dict(passed=False, reason="no low gap", **limits)
        y, other = ("yt", "yf") if value else ("yf", "yt")
        delays.append(start-at)
        duration.append(width)
        highs.append(max(v[y][a:b]))
        quiet.append(max(v[other][a:b]))
        gaps.append(min(max(v["yt"][k],v["yf"][k]) for k in range(previous,a)))
        precharge.append(max(min(v["xcell.gt"][k],v["xcell.gf"][k]) for k in range(previous,a)))
        previous = b
    gaps.append(max(v["yt"][-1],v["yf"][-1]))
    precharge.append(min(v["xcell.gt"][-1],v["xcell.gf"][-1]))
    if max(v["fast"]) > .5*supply:
        tap = edges(t, v["fast"], supply/2)["rise_ps"][-1]
        k = bisect_left(t, tap-CORNERS[corner].slew/2)
        limits["empty_tap_peak_v"] = round(max(max(v[pin][k:]) for pin in marks),5)
    valid = (min(highs) >= .9*supply and max(quiet) < .5*supply and max(gaps) <= .1*supply
             and min(precharge) >= .9*supply and limits.get("empty_tap_peak_v",0) < .5*supply
             and min(delays) > -CORNERS[corner].slew/2 and max(delays) < (starts[1]-starts[0])/2)
    return dict(passed=valid, min_peak_v=round(min(highs),5), max_quiet_v=round(max(quiet),5),
                max_gap_v=round(max(gaps),5), min_precharge_v=round(min(precharge),5),
                width_ps=[round(min(duration),3),round(max(duration),3)],
                delay_ps=[round(min(delays),3),round(max(delays),3)],
                rises_ps=[round(x,3) for x in delays], **limits)


def test(folder, op, corner="tt", load=11, phase=0, skew=0, profile="strong_gds", width=None):
    deck, starts, words, stop = create(op, corner, load, phase, skew, width=width)
    family.stage(folder, corner)
    (folder/"run.sp").write_text(deck)
    for name, content in family.cells(**family.PROFILES[profile]).items():
        (folder/name).write_text(content)
    run.simulate(folder)
    time, volts = read_raw(folder/"trace.raw", stop)
    measured = check(op, corner, starts, words, time, volts)
    return dict(op=op, corner=corner, load_ff=load, phase_ps=phase, skew_ps=skew,
                profile=profile, words=words, width_ps_in=width or CORNERS[corner].width,
                deck_sha256=sha256(deck.encode()).hexdigest(),
                samples_sha256=payload_sha256(folder/"trace.raw"), **measured)


def matrix(profile, corners=("tt",), loads=(11,)):
    family.sweep.fetch_models()
    folder = family.BUILD/"transition"
    results = []
    model = {}
    for corner in corners:
        for load in loads:
            delta = round(CORNERS[corner].width/6)
            for phase, skew in [(0, 0), (-delta, 0), (delta, 0), (0, delta), (None, 0)]:
                for op in ARITY:
                    if op == "sbuf" and skew:
                        continue
                    row = test(folder, op, corner, load, phase, skew, profile)
                    results.append(row)
                    print(profile, corner, load, phase, skew, op, row["passed"],
                          row.get("min_peak_v", row.get("reason")), flush=True)
            results.append(test(folder, "sxor3", corner, load, None, 0, profile,
                                width=round(CORNERS[corner].width*1.5)))
        model[corner] = {p.name:sha256(p.read_bytes()).hexdigest()
                         for p in sorted(folder.glob("*.spice"))}
    return dict(conditions=model, results=results)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("profile", choices=family.PROFILES)
    p.add_argument("--corners", nargs="+", default=["tt"], choices=CORNERS)
    p.add_argument("--loads", nargs="+", default=[11], type=int)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    data = matrix(args.profile, args.corners, args.loads)
    out = args.out or family.BUILD/f"transitions_{args.profile}.json"
    out.write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
