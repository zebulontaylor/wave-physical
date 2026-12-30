#!/usr/bin/env python3
"""Run a timing-aware placement against the same dot, clocks and cell masters."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_route import route
from surfing.grouping.group import Placement
from surfing.grouping.place import Rows
from surfing.wires import build
from surfing.wires.report import digest


def revised(source):
    from surfing.matched_place.place import optimize
    build.check_source(source, require_route=True)
    layout = Placement(source)
    reference = deepcopy(layout)
    optimize(layout)
    if (layout.graph != reference.graph or layout.rows != reference.rows or
            layout.lef != reference.lef or layout.ports != reference.ports or
            layout.fixed != reference.fixed or layout.instances.keys() != reference.instances.keys()):
        raise ValueError("expected a placement-only edit")
    for k, (x, y, orientation) in layout.instances.items():
        if (k in layout.fixed or k.startswith("cpad")) and layout.instances[k] != reference.instances[k]:
            raise ValueError(f"changed anchor or capacitor at {k}")
    if layout.instances == reference.instances:
        raise ValueError("identical placement")
    Rows(layout)
    return layout


def prepare(path, source):
    layout = revised(source)
    path.mkdir(parents=True)
    for name in ("graph.v", "source.spice", "layout.lef", "cells.lef", "support.lef",
                 "alternate.lef", "floorplan.tcl", "logic.lib"):
        shutil.copyfile(source/name, path/name)
    g = layout.graph
    g.update(source_trial=source.name, source_placement_sha256=digest(source/"placed.def"),
             source_spef_sha256=digest(source/"routed.spef"), placement_algorithm="matched")
    (path/"graph.json").write_text(json.dumps(g, sort_keys=True)+"\n")
    (path/"placement.tcl").write_text(layout.tcl())
    return g


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--source", default="dot4_tight")
    parser.add_argument("--inputs-only", action="store_true")
    args = parser.parse_args()
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]+", key) for key in (args.name, args.source)):
        parser.error("invalid build name")
    path = route.BUILD / args.name
    graph = prepare(path, route.BUILD / args.source)
    sys.path.insert(0, str(build.HERE))
    build.route(path, graph, inputs_only=args.inputs_only, reserve=.10, iteration_reports=True)
    if not args.inputs_only:
        from surfing.compact_route.audit import audit
        (path/"audit.json").write_text(json.dumps(audit(path), indent=2)+"\n")
        print(path/"audit.json")


if __name__ == "__main__":
    main()
