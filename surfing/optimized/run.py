#!/usr/bin/env python3
"""Measure an alternative dual-rail arithmetic network in connected ngspice."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.pulses.chain import spine
from surfing.pulses.sizing import tapered
from surfing.tile.run import CORNERS, Reject, design, measure, simulate, stage_deck
from optimized import VARIANTS, build
from patterns import analog

BUILD = HERE.parents[1] / "build/surfing/optimized"


def circuit(name, variant="fused", corner="tt", *, taper=False, keeper=False, wn=.95, **kwargs):
    """Use the v1b burst and loads. The default spine inverter width is 0.95 µm."""
    burst = analog(name)
    d = design(name, graph_obj=build(name, variant), corner=corner, wn=wn,
               spine_builder=tapered if taper else spine, by_output=variant != "staggered",
               words=[*burst, burst[-1]], energy=True, **kwargs)
    if keeper:
        if variant != "fused" or d["deck"].count('.include "parity.spice"') != 1:
            raise ValueError("the parity keeper requires the fused graph")
        d["libs"][d["libs"].index("fused/parity.spice")] = "fused/keeper.spice"
        d["deck"] = d["deck"].replace('.include "parity.spice"', '.include "keeper.spice"')
    return d


def graph_hash(g):
    return sha256((json.dumps(g, separators=(",", ":")) + "\n").encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=("dot4", "tile"))
    parser.add_argument("--variant", choices=VARIANTS, default="fused")
    parser.add_argument("--corner", choices=CORNERS, default="tt")
    parser.add_argument("--period", type=int)
    parser.add_argument("--step", type=int)
    parser.add_argument("--wn", type=float, default=.95, help="spine NMOS width in µm")
    parser.add_argument("--taper", action="store_true", help="slow down the first two inverter pairs")
    parser.add_argument("--keeper", action="store_true", help="use the cross-coupled parity keepers")
    parser.add_argument("--no-assist", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--remeasure", action="store_true")
    args = parser.parse_args()
    suffix = "_taper" if args.taper else ""
    if args.keeper:
        suffix += "_keeper"
    if args.wn != .95:
        suffix += f"_wn{args.wn:g}"
    if args.period is not None:
        suffix += f"_{args.period}ps"
    if args.step is not None:
        suffix += f"_step{args.step}"
    if args.no_assist:
        suffix += "_off"
    dest = args.out or BUILD / args.variant / args.corner / (args.name + suffix)
    d = circuit(args.name, args.variant, args.corner, step=args.step, period=args.period,
                taper=args.taper, keeper=args.keeper, wn=args.wn, assist=not args.no_assist)
    passed, failed = dest / "results.json", dest / "failure.json"
    if not args.remeasure:
        stage_deck(d, dest)
        passed.unlink(missing_ok=True)
        failed.unlink(missing_ok=True)
        simulate(dest)
    meta = dict(variant=args.variant, taper=args.taper, graph_sha256=graph_hash(d["graph"]))
    try:
        report = measure(d, dest)
    except Reject as err:
        failed.write_text(json.dumps(err.report | meta, indent=2, allow_nan=False) + "\n")
        passed.unlink(missing_ok=True)
        raise SystemExit(f"FAIL {args.name}, {err}. {failed}") from err
    passed.write_text(json.dumps(report | meta, indent=2, allow_nan=False) + "\n")
    failed.unlink(missing_ok=True)
    print(f"PASS {args.variant} {args.name}, {len(report['q'])} stored words, {passed}")


if __name__ == "__main__":
    main()
