"""Compare the same seven operand pairs with and without the three final zero results."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.deck import BUILD, HERE, digest
from surfing.compact_rc.holdout import COMPLEMENT, ZERO_PRODUCTS, graph, reads
from surfing.compact_wire.measure import common_reads
from surfing.tile.trace import edges, events, payload_sha256, read_raw


def group(time, values, vdd, roots, words, center):
    pins = [f"q{i}" for i in range(40)]
    reference = [graph.reference("tile", w) for w in words]
    bands = common_reads(time, values, pins, reference, roots, vdd)
    trials = []
    for delay in (center-20, center, center+20):
        times = [t+delay for t in roots]
        observed = reads(time, values, pins, times, reference, vdd)
        trials.append(dict(delay_ps=delay, bad_bits=sum(row["bad_bits"] for row in observed)))
    return dict(bits=40*len(roots), reads=trials,
                bands_ps=[[round(a,3), round(b,3)] for a,b in bands])


def recoveries(time, values, vdd, count):
    pair = ("t331", "n331")
    traces = {pin:edges(time, values[pin], .5*vdd) for pin in pair}
    events_331 = events(pair, traces)
    if len(events_331) != count:
        raise ValueError("gate 331 has a missing or extra pulse")
    rows = []
    for j, ((a, width, x), (b, _, y)) in enumerate(zip(events_331, events_331[1:])):
        lo, hi = bisect_right(time, a+width), bisect_left(time, b)
        both = [max(values[p][i] for p in pair) for i in range(lo, hi)]
        rows.append(dict(after_launch=j, bits=[x,y], gap_ps=round(b-a-width,3),
                         min_joint_v=round(min(both, default=.5*vdd),6),
                         below_10pct=sum(v < .1*vdd for v in both)))
    return rows


def summarize(scratch, name):
    case = json.loads((HERE/f"evidence/{name}.json").read_text())
    src, vdd = case["source"], case["supply_v"]
    words = src["words"]
    if words not in (COMPLEMENT, COMPLEMENT + ZERO_PRODUCTS):
        raise ValueError("expected the seven-word test or its ten-word extension")
    path = scratch/name
    raw = path/"trace.raw"
    if digest(path/"run.sp") != case["deck_sha256"] or payload_sha256(raw) != case["samples_sha256"]:
        raise ValueError("unexpected deck or samples")
    time, values = read_raw(raw, src["stop_ps"])
    roots = [src["rise_ps"] + i*src["period_ps"] for i in range(len(words))]
    center = case["fixed_capture"]["center_ps"]
    first = group(time, values, vdd, roots[:7], words[:7], center)
    result = dict(case=name, samples_sha256=case["samples_sha256"], first_seven=first,
                  recovery_331=recoveries(time, values, vdd, len(words)))
    if len(words) == 10:
        result["last_three"] = group(time, values, vdd, roots[7:], words[7:], center)
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+")
    parser.add_argument("--scratch", type=Path, default=BUILD)
    args = parser.parse_args()
    print(json.dumps([summarize(args.scratch, n) for n in args.cases], indent=2, allow_nan=False))
