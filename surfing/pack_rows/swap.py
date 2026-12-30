#!/usr/bin/env python3
"""Shorten a congested data rail by jointly rerouting one nearby rail."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import re
import shutil
import sys

HERE = Path(__file__).resolve()
# The Tcl hook executes the copy in build/surfing/compact_route/TRIAL.
sys.path.insert(0, str(HERE.parents[4] if HERE.parent.parent.parent.name == "surfing"
                      else HERE.parents[2]))
from surfing.compact_repairs import guides
from surfing.compact_repairs.compare import demand
from surfing.compact_route.audit import audit
from surfing.wires import build
from surfing.wires.report import digest


def exchange(layout, nets, pitch, free, target):
    """Try moving one nearby guide, allowing it up to two extra grid steps."""
    eligible = {}
    for name, boxes in nets.items():
        if not re.fullmatch(r"[nt]\d+", name) or any(v%pitch for b in boxes for v in b[:4]):
            continue
        pts, edges = guides.expand(boxes, pitch)
        pins = {(x//pitch, y//pitch, 2) for x, y in map(layout.pin, layout.graph["nets"][name])}
        if 2 <= len(pins) <= 3 and pins <= pts:
            eligible[name] = pins, edges
    if target not in eligible:
        raise ValueError(f"expected an interior data guide with two or three terminals on {target}")
    pins, old = eligible.pop(target)
    xs, ys, _ = zip(*pins)
    best = None
    for name, (other_pins, other) in eligible.items():
        if not any(min(xs)-2 <= x <= max(xs)+2 and min(ys)-2 <= y <= max(ys)+2
                   and free[x, y, z] == 0 for x, y, z in other):
            continue
        # Release only the second net. The tree builder gives the first
        # net credit for its original tracks during the path search.
        room = free.copy()
        for edge in other:
            room[edge] += 1
        trial = guides.tree(pins, room, old)
        if not trial or len(trial[1]) > len(old)-4:
            continue
        for edge in old-trial[1]:
            room[edge] += 1
        for edge in trial[1]-old:
            room[edge] -= 1
        second = guides.tree(other_pins, room, set())
        if not second or len(second[1]) > len(other)+2:
            continue
        score = len(trial[1]), len(second[1])-len(other), name
        if not best or score < best[0]:
            best = score, trial, second
    if not best:
        raise ValueError(f"no two-rail repair for {target}")
    (_, _, name), trial, second = best
    revised = nets.copy()
    changes = {}
    for key, route, terminals, edges in ((target, trial, pins, old), (name, second, *eligible[name])):
        pts, moved = route
        if not terminals <= pts:
            raise ValueError(f"lost terminal on {key}")
        revised[key] = guides.strips(pts, moved, pitch)
        changes[key] = dict(original_steps=len(edges), repaired_steps=len(moved),
                            terminals=sorted(terminals))
    return revised, changes


def plan(path, verify=False):
    pitch, free = guides.capacity((path/"capacity.tsv").read_text())
    nets = guides.parse((path/"route.guide").read_text())
    target = (path/"target.txt").read_text().strip()
    revised, changes = exchange(guides.placement(path), nets, pitch, free, target)
    tracks = demand(nets, revised, pitch, free, guides.die_size(path))
    text = guides.serialize(revised)
    info = dict(pitch_nm=pitch, target=target, changes=changes, tracks=tracks,
                sha256={k:digest(path/k) for k in ("placed.def", "route.guide", "capacity.tsv")})
    record = json.dumps(info, indent=2)+"\n"
    if verify:
        actual = guides.parse((path/"imported.guide").read_text())
        if (actual.keys() != nets.keys() or (path/"repaired.guide").read_text() != text
                or (path/"exchange.json").read_text() != record
                or any(Counter(actual[k]) != Counter(revised[k]) for k in nets)):
            raise ValueError("guide import differs from the planned exchange")
    else:
        (path/"repaired.guide").write_text(text)
        (path/"exchange.json").write_text(record)
    return info


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--source", default="dot4_pack134", help="routed sibling dot trial")
    parser.add_argument("--target", default="n139")
    parser.add_argument("--hook", action="store_true", help="run inside the global routing hook")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--inputs-only", action="store_true")
    args = parser.parse_args()
    path = args.path
    if args.hook:
        print(plan(path, args.verify)["changes"])
        return
    source = path.with_name(args.source)
    graph = json.loads((source/"graph.json").read_text())
    if graph["design"] != "dot4" or not graph.get("compacted"):
        parser.error("expected an extracted compacted dot")
    measured = audit(source)
    path.mkdir(parents=True)
    for file in ("graph.v", "graph.json", "logic.lib", "source.spice", "cells.lef",
                 "layout.lef", "support.lef", "alternate.lef", "floorplan.tcl", "placement.tcl"):
        shutil.copyfile(source/file, path/file)
        if digest(path/file) != measured["sha256"][file]:
            raise ValueError(f"changed source input {file}")
    (path/"target.txt").write_text(args.target+"\n")
    shutil.copyfile(HERE, path/"swap.py")
    tcl = Path(guides.__file__).with_suffix(".tcl").read_text()
    (path/"swap.tcl").write_text(tcl.replace("guides.py .", "swap.py . --hook"))
    marker = "report_wire_length -global_route -summary\n"
    script = build.route_script(iteration_reports=True)
    if script.count(marker) != 1 or tcl.count("guides.py .") != 2:
        raise ValueError("unexpected guide hook")
    sys.path.insert(0, str(build.HERE))
    build.route(path, graph, inputs_only=args.inputs_only, reserve=measured["routing_reserve"],
                custom_tcl=script.replace(marker, marker+"source swap.tcl\n"))
    if not args.inputs_only:
        info = plan(path, verify=True)
        result = audit(path)
        result.update(iteration_reports=True, guide_exchange=info)
        (path/"audit.json").write_text(json.dumps(result, indent=2)+"\n")


if __name__ == "__main__":
    main()
