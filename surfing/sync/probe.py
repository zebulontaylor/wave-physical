"""Check both clock widths at 104 loaded DFFs before simulating the data path."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.sync.registered import BUILD, HERE, buffered_spine, design, run, simulate
from surfing.sync.check import budgets, slews
from surfing.tile.measure import payload_sha256, span
from surfing.tile.trace import edges, read_raw, rising, widths


def probe(corner, period, *, split=False, direct=False):
    d = design("tile", corner, period, words=[0, 2**64-1], split=split, direct=direct)
    clock = d["clock"]
    prefix, _, _ = d["deck"].partition(clock["cells_and_wires"][0])
    text = [prefix, *clock["cells_and_wires"]]
    text.append(run.sweep.source("din", "din 0", [1.8*period], period, [d["supply_v"]]))
    for k, node in enumerate(clock["drivers"]):
        text.append(buffered_spine(1, f"b{k}_", root=node, short=True, wn=.95, direct=direct))
        text.append(f"Cextra{k}_0 b{k}_0 0 14f")
    for i, node in enumerate(clock["launch"] + clock["capture"]):
        text.extend([f"Xl{i} {node} din 0 0 vdd vdd q{i} dfxtp_1",
                     f"Cq{i} q{i} 0 6f", f".save v(q{i})"])
    text.extend(f".save v({node})" for node in clock["leaves"])
    step = d["step_ps"]
    text.extend([".control", "set num_threads=1", f"tran {step}p {5*period}p 0 {step}p",
                 "write trace.raw all", "quit", ".endc", ".end", ""])
    d["deck"] = "\n".join(text)
    return d


def screen(d, dest):
    if (dest / "run.sp").read_text() != d["deck"]:
        raise ValueError(f"changed probe deck in {dest}")
    period, corner = d["source"]["period_ps"], d["corner"]
    voltage = d["supply_v"]
    limits = json.loads((HERE / "limits.json").read_text())[corner+"_tree"]
    budget = budgets(period, limits)
    raw = dest / "trace.raw"
    time, signals = read_raw(raw, 5*period)
    records = {}
    for node in d["clock"]["leaves"]:
        waveform = signals[node]
        clk = edges(time, waveform, voltage/2)
        if len(rising(clk)) != 4 or min(clk["peak_v"]) < .9*voltage:
            raise ValueError(f"{node} incomplete clock")
        slew = slews(time, waveform, voltage)
        if min(slew) < limits["min_slew_ps"] or max(slew) > limits["max_clock_slew_ps"]:
            raise ValueError(f"{node} outside clock slew envelope")
        high = widths(clk)
        low = [t-r for t, r in zip(rising(clk)[1:], clk["fall_ps"])]
        delay = [t-(i+1)*period for i, t in enumerate(rising(clk))]
        records[node] = dict(delay_ps=span(delay), slew_ps=span(slew),
                             high_ps=span(high), low_ps=span(low),
                             high_slack_ps=round(min(high)-budget["clock_high"], 3),
                             low_slack_ps=round(min(low)-budget["clock_low"], 3))
    passed = all(min(r["high_slack_ps"], r["low_slack_ps"]) >= 0 for r in records.values())
    return dict(corner=corner, period_ps=period, passed=passed, leaves=records,
                deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                samples_sha256=payload_sha256(raw))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse", action="store_true")
    parser.add_argument("--out", type=Path, default=BUILD)
    parser.add_argument("--split", action="store_true", help="check the split clock tree at 1000 ps TT")
    args = parser.parse_args()
    result = []
    variants = [("tt", 1000)] if args.split else [("tt", 1200), ("ff", 800), ("ss", 4300)]
    for corner, period in variants:
        d = probe(corner, period, split=args.split)
        dest = args.out / (("cts_split_" if args.split else "cts_")+corner)
        if not args.reuse:
            dest.mkdir(parents=True, exist_ok=False)
            simulate(d, dest)
        result.append(screen(d, dest))
    filename = "widths_split.json" if args.split else "widths.json"
    (args.out / filename).write_text(json.dumps(result, indent=2)+"\n")
    expected = [True] if args.split else [True, True, False]
    if [r["passed"] for r in result] != expected:
        raise ValueError("unexpected initial clock width results")
    print("Split TT fits." if args.split else "TT and FF fit. SS at 4300 ps misses a pulse constraint.")
