"""Stop before detailed routing if a global guide predicts excessive wire load."""

from argparse import ArgumentParser
from collections import Counter
import json
from math import fsum, isfinite
from pathlib import Path
import shutil

from surfing.compact_repairs import guides as grid
from surfing.compile_rc import estimate_net
from surfing.compile_route import detours, execute, partition
from surfing.pre_rc.guide import RAW
from surfing.wires.report import digest, group

REJECT = 42


def check_limit(limit):
    if type(limit) not in (float, int) or not isfinite(limit) or limit <= 0:
        raise ValueError("detour limit must be a finite positive capacitance in fF")


def install(path, script, limit):
    check_limit(limit)
    marker = "detailed_route -no_pin_access "
    if script.count(marker) != 1 or (path/"detour_screen.json").exists():
        raise ValueError("expected one new detailed routing command")
    shutil.copyfile(Path(__file__), path/"guide_screen.py")
    hook = (f'set flagged [exec $::env(WIRE_PYTHON) -B guide_screen.py . --limit-ff {float(limit)} --record]\n'
            'puts "DETOURS flagged=$flagged"\n'
            f'if {{$flagged > 0}} {{exit {REJECT}}}\n')
    return script.replace(marker, hook + marker)


def _rank(rows, key, limit):
    """Apply the same strict thresholds to guessed and measured loads."""
    peak = max((r["estimated_ff"] for r in rows), default=0)
    flagged = [r for r in rows if r[key] > limit and partition.detour_weight(r[key], r["estimated_ff"], peak)]
    return sorted(flagged, key=lambda r: (-r[key], r["net"]))


def _summary(rows, limit):
    flagged = _rank(rows, "guide_ff", limit)
    return dict(nets=len(rows), flagged=len(flagged),
                estimated_peak_ff=round(max((r["estimated_ff"] for r in rows), default=0), 6),
                guide_peak_ff=round(max((r["guide_ff"] for r in rows), default=0), 6),
                worst=[dict(net=r["net"], steps=r["steps"], guide_ff=round(r["guide_ff"], 6),
                            estimated_ff=round(r["estimated_ff"], 6)) for r in flagged[:4]])


def _outcome(rows, measured, limit):
    expected = _rank(rows, "guide_ff", limit)
    actual = _rank([dict(r, measured_ff=measured[r["net"]]["cap_ff"]) for r in rows], "measured_ff", limit)
    left, right = {r["net"] for r in expected}, {r["net"] for r in actual}
    return dict(predicted=len(left), measured=len(right), both=len(left & right),
                false_alarms=sorted(left-right), misses=sorted(right-left),
                measured_peak_ff=max((measured[r["net"]]["cap_ff"] for r in rows), default=0))


def predict(path, limit, *, compare=False):
    """Count each planar guide edge once, with a met2 proxy for lower metals."""
    check_limit(limit)
    layout, placement_hash = detours.layout_at(path)
    name = "imported.guide" if (path/"guides.tcl").is_file() else "route.guide"
    routes = grid.parse((path/name).read_text())
    required = partition.monitored_pins(layout.graph)
    if not routes or not required.keys() <= routes.keys():
        raise ValueError("missing expected internal guides")
    die = grid.die_size(path)
    pitch = Counter(min(c-a, d-b) for boxes in routes.values() for a,b,c,d,_ in boxes).most_common(1)[0][0]
    if pitch <= 0:
        raise ValueError("invalid routing grid pitch")
    rows = {"data": [], "branch": [], "leaf": []}
    for net in sorted(required):
        _, edges = grid.expand(routes[net], pitch, die)
        capacitance = fsum(RAW["cap_ff"][max(2, z)-2] for _,_,z in edges) * pitch / 1000
        rows[group(net)].append(dict(net=net, estimated_ff=estimate_net(layout, net)["cap_ff"],
                                     guide_ff=capacitance, steps=len(edges)))
    families = {k:_summary(v, limit) for k,v in rows.items()}
    files = ("graph.json", "cells.lef", "placement.tcl", "placed.def", name)
    report = dict(limit_ff=float(limit), ratio=partition.DETOUR_RATIO, pitch_nm=pitch,
                  families=families, flagged=sum(f["flagged"] for f in families.values()),
                  sha256={n:digest(path/n) for n in files})
    if compare:
        # Do not open detailed routing outputs until the predictions are complete.
        execute.verify(path)
        truth = partition.bind_control(layout.graph, placement_hash, path)
        report["spef_sha256"] = truth["spef_sha256"]
        report["outcome"] = {k:_outcome(v, truth["measured"], limit) for k,v in rows.items()}
    return report


def verify(path, limit):
    record = path/"detour_screen.json"
    expected = predict(path, limit)
    if json.loads(record.read_text()) != expected:
        raise ValueError("detour report differs from the global guides")
    return dict(flagged=expected["flagged"], sha256=digest(record))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--limit-ff", required=True, type=float)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--compare", action="store_true", help="score against a completed route's SPEF")
    mode.add_argument("--record", action="store_true", help="write the decision for the running router")
    args = parser.parse_args()
    result = predict(args.path, args.limit_ff, compare=args.compare)
    report = json.dumps(result, indent=2, sort_keys=True, allow_nan=False)
    if args.record:
        with (args.path/"detour_screen.json").open("x") as out:
            out.write(report+"\n")
        print(result["flagged"])
    else:
        print(report)


if __name__ == "__main__":
    main()
