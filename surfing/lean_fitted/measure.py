"""Measure the extracted inset cells under consecutive operand-dependent pulses."""

import argparse
from bisect import bisect_left
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.cells.characterize import CORNERS, source
from surfing.lean.characterize import ARITY, expected, transitions
from surfing.lean import family
from surfing.tile import run
from surfing.tile.trace import edges, events, payload_sha256, read_raw

HERE = Path(__file__).resolve().parent
BUILD = family.BUILD.parent / "lean_fitted"
VDD = CORNERS["tt"].volts


def branch(op, word, args):
    """Return the first conducting pull-down path in the inset circuit."""
    active = list(range(len(args)))
    if op == "sand" and word != 3:
        active = [min((i for i in active if not (word >> i & 1)), key=lambda i:args[i][0])]
    if op == "smaj":
        active = sorted((i for i in active if (word >> i & 1) == expected(op, word)),
                        key=lambda i:args[i][0])[:2]
    return max(args[i][0] for i in active), min(args[i][1] for i in active)


def patterns(op, holdout=False, extended=False):
    """Times are relative to the 50% timing-pin rise, in ps."""
    if holdout:
        shapes = [(-14, 197, 204, 23), (-48, 254, 194, -18), (-80, 303, 208, 32),
                  (75, 208, 204, 25), (-102, 331, 194, 0)]
        loads = (4.5, 8.5)
    elif extended:
        shapes = [(60,220,200,0), (100,180,200,0), (140,140,200,0), (-115,340,205,0),
                  (55,215,200,-60), (100,180,200,-85), (-110,350,200,0)]
        loads = (3, 6, 11)
    else:
        shapes = [(0, 170, 200, 0), (-30, 240, 190, 0), (-60, 275, 200, 0),
                  (-90, 310, 210, 0), (15, 245, 200, 0),
                  (-15, 230, 200, -45), (-48, 260, 200, 45), (-55, 300, 210, -45)]
        loads = (3, 6, 11)
    for load in loads:
        for phase, width, fast, skew in shapes:
            yield dict(load_ff=load, phase_ps=phase, width_ps=width, fast_width_ps=fast,
                       skew_ps=skew, period_ps=480, slew_ps=67 if holdout else 80)


def build(op, trials, *, holdout=False):
    c = CORNERS["tt"]
    names = [pin+rail for pin in "abc"[:ARITY[op]] for rail in "tf"]
    arrivals = {name:[] for name in names+["fast"]}
    records = []
    t = 480
    for trial_id, spec in enumerate(trials):
        words = transitions(ARITY[op])
        if holdout:
            words.reverse()
        for j, word in enumerate(words):
            args = []
            for i in range(ARITY[op]):
                name = names[2*i+1-(word >> i & 1)]
                offset = spec["skew_ps"] if i == j % ARITY[op] and ARITY[op] > 1 else 0
                start = t + spec["phase_ps"] + offset
                width = spec["width_ps"]
                arrivals[name].append((start, width))
                args.append([start, start+width])
            arrivals["fast"].append((t, spec["fast_width_ps"]))
            records.append(dict(op=op, trial_id=trial_id, launch=j, prev=words[j-1] if j else None,
                                word=word, args_ps=args, fast_ps=[t, t+spec["fast_width_ps"]],
                                load_ff=spec["load_ff"]))
            t += spec["period_ps"]
        # A stimulus change between trials gets extra idle time. The first
        # launch primes the cell before the ordered transitions in each trial.
        t += 2*spec["period_ps"]
    if len({s["load_ff"] for s in trials}) != 1 or len({s["slew_ps"] for s in trials}) != 1:
        raise ValueError("one load and one ramp per transient")
    stop = t
    load = trials[0]["load_ff"]
    lines = [f"Inset {op} consecutive pulses", ".option scale=1u klu", f".temp {c.temp}",
             ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
             '.include "models.spice"', '.include "and.spice"', '.include "dual.spice"',
             f"Vdd vdd 0 {c.volts}"]
    for pin, seq in arrivals.items():
        slew = 100 if pin == "fast" else trials[0]["slew_ps"]
        if any(a+w+slew >= b for (a,w),(b,_) in zip(seq,seq[1:])):
            raise ValueError(f"overlapping ramp at {pin}")
        lines.append(source(pin, seq, replace(c, slew=slew)))
    lines += [f"Xcell {' '.join(names)} fast yt yf vdd {op}", f"Ct yt 0 {load}f", f"Cf yf 0 {load}f",
              ".save v(yt) v(yf) v(xcell.gt) v(xcell.gf) v(fast)",
              ".control", "set num_threads=1", f"tran {c.step}p {stop}p 0 {c.step}p",
              "write trace.raw all", "quit", ".endc", ".end", ""]
    return "\n".join(lines), records, stop


def measurements(time, signals, rows):
    """Require both output rails low and both drains charged before the next launch."""
    high = [max(a,b) for a,b in zip(signals["yt"], signals["yf"], strict=True)]
    low = [min(a,b) for a,b in zip(signals["xcell.gt"], signals["xcell.gf"], strict=True)]
    marks = {p:edges(time, signals[p], VDD/2) for p in ("yt", "yf")}
    pulses = events(("yt", "yf"), marks)
    rises = [r for r, _, _ in pulses]
    record = edges(time,signals["fast"],VDD/2)
    if [list(pair) for pair in zip(record["rise_ps"],record["fall_ps"],strict=True)] != [r["fast_ps"] for r in rows]:
        raise ValueError("timing pulse count or placement changed")
    previous = 0
    boundaries = [min(a for a,_ in [r["fast_ps"],*r["args_ps"]]) for r in rows] + [time[-1]]
    for i,row in enumerate(rows):
        a,b = boundaries[i:i+2]
        start,end = bisect_left(time,previous),bisect_left(time,a)
        if not start < end:
            raise ValueError(f"no gap before {i}")
        ready = next((time[k] for k in range(start,end)
                      if high[k] <= .1*VDD and low[k] >= .9*VDD), None)
        trigger,last = branch(row["op"],row["word"],row["args_ps"])
        selected = pulses[bisect_left(rises,a):bisect_left(rises,b)]
        bit = expected(row["op"],row["word"])
        pulse = None
        if len(selected)==1 and selected[0][2]==bit:
            at,width,_ = selected[0]
            pulse = [at,round(at+width,3)]
        active = "yt" if bit else "yf"
        quiet = "yf" if bit else "yt"
        stop = bisect_left(time,b)
        peak = max(signals[active][end:stop])
        wrong = max(signals[quiet][end:stop])
        row.update(out_ps=pulse, peak_v=round(peak,5), quiet_v=round(wrong,5),
                   gap_v=round(min(high[start:end]),5), precharge_v=round(max(low[start:end]),5),
                   ready_ps=None if ready is None else round(ready,3),
                   trigger_ps=trigger, overlap_ps=last-trigger,
                   valid=(ready is not None and pulse is not None and peak>=.9*VDD
                          and wrong<.5*VDD and pulse[0]>trigger and pulse[1]<b))
        if pulse is None:
            row["observed"] = selected
        previous = max(a[1] for a in [row["fast_ps"],*row["args_ps"]])


def collect(*, holdout=False, extended=False):
    family.sweep.fetch_models()
    BUILD.mkdir(parents=True, exist_ok=True)
    rows, batches = [], []
    with TemporaryDirectory(dir=BUILD) as tmp:
        dest = Path(tmp)
        family.stage(dest, "tt")
        cells = family.cells(**family.PROFILES["inset_gds"])
        (dest/"dual.spice").write_text(cells["dual.spice"])
        includes = {p.name:sha256(p.read_bytes()).hexdigest() for p in sorted(dest.glob("*.spice"))}
        for op in ARITY:
            configs = list(patterns(op, holdout, extended))
            for load in sorted({s["load_ff"] for s in configs}):
                trials = [s for s in configs if s["load_ff"] == load]
                text, records, stop = build(op, trials, holdout=holdout)
                (dest/"run.sp").write_text(text)
                run.simulate(dest)
                time, signals = read_raw(dest/"trace.raw", stop)
                measurements(time, signals, records)
                if extended:
                    base = sum(s["load_ff"] == load for s in patterns(op))
                    for row in records:
                        row["trial_id"] += base
                batches.append(dict(op=op, load_ff=load, trials=trials,
                                    deck_sha256=sha256(text.encode()).hexdigest(),
                                    samples_sha256=payload_sha256(dest/"trace.raw")))
                rows.extend(records)
                print(op, load, len(records), Counter(r["valid"] for r in records), flush=True)
    return dict(profile="inset_gds", corner="tt", voltage_v=VDD, period_ps=480,
                holdout=holdout, includes_sha256=includes, batches=batches, observations=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--holdout", action="store_true")
    mode.add_argument("--extended", action="store_true")
    opts = parser.parse_args()
    result = collect(**vars(opts))
    path = BUILD / ("holdout.json" if opts.holdout else ("late.json" if opts.extended else "tt.json"))
    path.write_text(json.dumps(result,separators=(",",":"),allow_nan=False)+"\n")
