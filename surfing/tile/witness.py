"""Replay local traffic around the first and worst fitted overlap warnings."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.tile.measure import Reject, measure
from surfing.tile.run import BUILD, variant, rail, simulate, stage_deck
from surfing.tile.trace import edges, events, read_raw

# Launch IDs are from the long replay. Each four-word window includes two
# predecessors and one successor. The two windows run back-to-back here.
WINDOWS = {
    "dot4": [
        (104, 474, [4211198556, 2959007432, 2512048501, 1160075671]),
        (3552, 474, [4089715481, 2929227119, 402652741, 2048209145]),
    ],
    "tile": [
        (162, 1961, [10683642729870190617, 5957422752901758857,
                     18222307170241490486, 6833095008762592234]),
        (9196, 1960, [12287862648717557718, 5223898209249507625,
                      1248947830123587611, 15160857541987437323]),
    ],
}


def circuit(name, corner="tt", repair=False):
    words = [w for _, _, group in WINDOWS[name] for w in group]
    return variant(name, "repair" if repair else "v1", corner=corner, words=words)


def focus(d, dest):
    time, signals = read_raw(dest / "trace.raw", d["source"]["stop_ps"])
    g = d["graph"]
    rows = []
    for i, (original, gate_id, _) in enumerate(WINDOWS[d["name"]]):
        launch = 4*i + 2
        gate = next(n for n in g["nodes"] if n["id"] == gate_id)
        if gate["op"] != "sxor" or gate_id not in g["outputs"]:
            raise ValueError("expected an output XOR")
        args = gate["args"]
        names = [pin for bit in [*args, gate_id] for pin in rail(bit)]
        fast = f"f{gate_id}"
        q = f"q{g['outputs'].index(gate_id)}"
        times = {n:edges(time, signals[n], d["supply_v"]/2) for n in [*names, fast, q]}
        row = dict(replay_launch=original, launch=launch, gate=gate_id, args=args,
                   fast=fast, q=q, edges=times)
        # With a missing event, indexing later crossings by launch is ambiguous.
        if all(sum(len(times[n]["rise_ps"]) for n in rail(k)) == len(d["source"]["words"])
               for k in [*args, gate_id]):
            left, right, out = (events(rail(k), times)[launch] for k in [*args, gate_id])
            trigger = max(left[0], right[0])
            expiry = min(left[0]+left[1], right[0]+right[1])
            row.update(input_overlap_ps=round(expiry-trigger, 3),
                       output_width_ps=out[1], output_bit=out[2],
                       gate_delay_ps=round(out[0]-trigger, 3))
        rows.append(row)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name", choices=WINDOWS)
    p.add_argument("--corner", choices=("tt", "ff", "ss"), default="tt")
    p.add_argument("--repair", action="store_true", help="widen the later inverter pairs")
    p.add_argument("--recheck", action="store_true")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    label = f"{args.name}_{args.corner}" + ("_repair" if args.repair else "")
    dest = args.out or BUILD / "witness" / label
    d = circuit(args.name, args.corner, args.repair)
    if not args.recheck:
        stage_deck(d, dest)
        simulate(dest)
    try:
        result = measure(d, dest)
    except Reject as err:
        result = err.report
    result["witnesses"] = focus(d, dest)
    failed = result.get("failure")
    report = dest / ("failure.json" if failed else "results.json")
    report.write_text(json.dumps(result, allow_nan=False, indent=2)+"\n")
    if failed:
        raise SystemExit(f"FAIL {args.name}, {failed['reason']}. {report}")
    print(f"PASS {args.name}, {len(result['q'])} stored words. {report}")


if __name__ == "__main__":
    main()
