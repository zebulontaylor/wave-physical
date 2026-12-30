"""Measure a loaded 15-tap timing spine and TX4 bank at one tile launch rate."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PHYSICAL = HERE.parents[1]
sys.path[:0] = [str(HERE.parent / "pulses"), str(PHYSICAL)]
import measure
import profile_case
from variants import simulate
from surfing.io import accelerated, fanout
from surfing.tile.shared import stage


def timing_case(corner, period):
    name, deck, nodes, case = profile_case.build("fanout", corner, period, "1.15")
    # Let the last high pulse propagate through all taps and return to zero.
    stop = case["root_ps"][-1] + {"tt": 2400, "ff": 1700, "ss": 7200}[corner] + 1.375
    deck = deck.replace(f"{case['stop_ps']}p 0 ", f"{stop}p 0 ")
    case.update(stop_ps=stop, deck_sha256=sha256(deck.encode()).hexdigest())
    return name, deck, nodes, case


def capture(corner, period):
    dest = PHYSICAL / f"build/surfing/optimized-screen-{corner}-{period}"
    measure.BUILD = dest
    measure.sweep.fetch_models()
    stage(dest / corner, corner)
    t, v, case = simulate(*timing_case(corner, period))
    try:
        case["leaves"] = measure.rows(t, v, case, "pin")
    except ValueError as err:
        # The independent TX4 deck builds its own physical clock from
        # root parameters. Preserve a failed chain as a negative control.
        case["rejected"] = str(err)
    timing = dest / "timing.json"
    timing.write_text(json.dumps({"fanout": {"1.15": {corner: case}}}, indent=2) + "\n")
    if "rejected" in case:
        print("Timing rejection", case["rejected"], flush=True)
    else:
        print("Loaded taps", [r["rise_ps"][-1] for r in case["leaves"]], flush=True)
    fanout.BUILD = dest / "tx"
    deck, meta = accelerated.deck(corner, 4, timing)
    t, v = fanout.simulate(corner, "tx4", deck, meta)
    row = dict(corner=corner, pairs=4, shared=True, period_ps=period, wire_um=0,
               extracted=False, deck_sha256=sha256(deck.encode()).hexdigest())
    output = dest / "tx4.json"
    output.unlink(missing_ok=True)
    try:
        row.update(fanout.measure(corner, period, meta, t, v))
    except ValueError as err:
        raise SystemExit(f"TX4 rejection at {period} ps: {err}") from err
    if "rejected" in case:
        raise SystemExit(f"Timing rejection at {period} ps: {case['rejected']}")
    output.write_text(json.dumps({"cases": [row]}, indent=2) + "\n")
    print("TX4", row["launch_to_data_ps"], row["data"]["width_ps"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("period", type=int)
    parser.add_argument("--corner", choices=("tt", "ff", "ss"), default="tt")
    args = parser.parse_args()
    capture(args.corner, args.period)
