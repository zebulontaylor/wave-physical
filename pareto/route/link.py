"""Check a shifted tile against the physical input load of the existing K=2 FIFO."""

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from boundary.interface import TILES, interface
from boundary.report import inventory
from boundary.run import TOP
from screen import CORNERS, digest, dump
from trial import read, verify_hashes


def link(source, boundary, tag):
    """Use the five-word input as a load model, independent of the valid schedule."""
    work = ROOT / "build/pareto/route" / source.name / "receiver"
    work.mkdir(parents=True, exist_ok=True)
    receive = boundary / "route" / TOP
    report = read(boundary / "results.json")
    verify_hashes([receive / "routed.v", receive / "routed.spef", boundary / TOP / "mapped.json"],
                  report["sha256"])
    if not (work / "route").exists():
        (work / "route").symlink_to(boundary / "route", target_is_directory=True)
    if (work / "route").resolve() != boundary / "route":
        raise ValueError("receiver path changed")
    tile = source.name
    route = source / "route/tiledcompact_wave"
    trial = read(route / "trial.json")
    clocks, groups = inventory(read(boundary / TOP / "mapped.json")["modules"][TOP])
    TILES[tile] = "tiledcompact_wave"
    corner, = [c for c in CORNERS if c.startswith(tag + "_")]
    pins = interface(work, tile, route, corner, 0, clocks, groups)
    setup = max((p["late_ps"] + p["setup_ps"], name) for name, p in pins.items())
    hold = min((p["early_ps"] - p["hold_ps"], name) for name, p in pins.items())
    summary = dict(trial=tile, corner=corner, uncertainty_ps=report["uncertainty_ps"],
                   trial_sha256=digest(route / "trial.json"), receiver_sha256=digest(boundary / "results.json"),
                   receiver_k=report["k"], receiver_words=report["depth"],
                   receiver_internal_floor_ps=report["corners"][corner]["0"]["min_period_ps"],
                   receiver_setup_period_ps=setup[0], setup_pin=setup[1],
                   receiver_hold_slack_ps=hold[0], hold_pin=hold[1],
                   tile_clock=trial["clock"][corner], pins=pins)
    dump(work / f"{tag}.json", summary)
    print({k: v for k, v in summary.items() if k != "pins"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial")
    parser.add_argument("--boundary", type=Path, default=ROOT / "build/boundary/k2")
    parser.add_argument("--corner", choices=("tt", "ff", "ss"), default="tt")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.trial):
        parser.error("invalid trial name")
    link(ROOT / "build/trials" / args.trial, args.boundary.resolve(), args.corner)
