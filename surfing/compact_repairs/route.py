#!/usr/bin/env python3
"""Route the replicated tile with capacity-limited guide repairs before TritonRoute."""

import argparse
import json
from pathlib import Path
import re
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.compact_repairs import guides
from surfing.compact_route import repeat
from surfing.compact_route.audit import audit
from surfing.wires import build
from surfing.wires.report import digest


def prepare(path, seed, *, inputs_only=False, leaf_guides=False, matched=False, edge_detours=None):
    if matched:
        from surfing.compact_route.matched import prepare as prepare_dot
        graph = prepare_dot(path, seed)
    else:
        graph = repeat.prepare(path, seed)
    base = build.route_script(iteration_reports=True)
    marker = "report_wire_length -global_route -summary\n"
    if base.count(marker) != 1:
        raise ValueError("unexpected global routing script")
    for filename in ("guides.py", "guides.tcl"):
        shutil.copyfile(HERE/filename, path/filename)
    if leaf_guides:
        (path/"leaf_guides").touch()
    if edge_detours is not None:
        (path/"edge_detours").write_text(f"{edge_detours}\n")
    sys.path.insert(0, str(build.HERE))
    build.route(path, graph, inputs_only=inputs_only, reserve=.10,
                custom_tcl=base.replace(marker, marker+"source guides.tcl\n"))


def verify(path):
    info = guides.run(path, verify=True)
    results = json.loads((path/"results.json").read_text())
    for name in ("guides.py", "guides.tcl", "repairs.json", "capacity.tsv",
                 "route.guide", "repaired.guide", "imported.guide"):
        results["sha256"][name] = digest(path/name)
    (path/"results.json").write_text(json.dumps(results, indent=2)+"\n")
    checked = audit(path)
    checked.update(iteration_reports=True, repaired_guides=info["changed"])
    (path/"audit.json").write_text(json.dumps(checked, indent=2)+"\n")
    print(path/"audit.json", checked["rail_loads"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--source", default="dot4_tight")
    parser.add_argument("--inputs-only", action="store_true")
    parser.add_argument("--leaf-guides", action="store_true",
                        help="screen timing leaves, plus branches in edge mode, for lower wire loads")
    parser.add_argument("--matched", action="store_true", help="use the matched dot placement")
    parser.add_argument("--edge-detours", type=int, metavar="N",
                        help="only repair guides touching the die edge at least N steps over span")
    args = parser.parse_args()
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]+", k) for k in (args.name, args.source)):
        parser.error("invalid trial name")
    if args.edge_detours is not None and args.edge_detours < 9:
        parser.error("edge detours require at least nine excess steps")
    folder = repeat.route.BUILD/args.name
    prepare(folder, repeat.route.BUILD/args.source, inputs_only=args.inputs_only,
            leaf_guides=args.leaf_guides, matched=args.matched, edge_detours=args.edge_detours)
    if not args.inputs_only:
        verify(folder)
