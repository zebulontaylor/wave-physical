"""Place four copies of a routed scheduled dot and check their combined pin geometry."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from surfing.compact_route import audit, repeat, route
from surfing.factor_graph.tile import assemble
from surfing.grouping.group import Placement
from surfing.grouping.place import Rows
from surfing.wires import build
from surfing.wires.report import digest, extract


def template(source):
    build.check_source(source, require_route=True)
    local = json.loads((source/"graph.json").read_text())
    d, graph, inventory = assemble(local["topology"], template=local)
    graph.update(source_trial=source.name, source_placement_sha256=digest(source/"placed.def"),
                 source_spef_sha256=digest(source/"routed.spef"))
    return repeat.replicate(source, graph, d["instances"]), d["deck"], inventory


def inputs(path, source):
    layout, deck, inventory = template(source)
    path.mkdir(parents=True)
    (path/"source.spice").write_text(deck)
    graph = layout.graph
    build.write_inputs(path, graph, inventory["cell_area_um2"]/graph["core_um"]**2,
                       source/"layout.lef", source/"support.lef", alternate=source/"alternate.lef",
                       support_names=route.control_names(graph))
    if (graph["counts"] != inventory["counts"] or graph["cell_area_um2"] != inventory["cell_area_um2"]
            or digest(path/"cells.lef") != digest(source/"cells.lef")):
        raise ValueError("wrong tile inventory or geometry")
    (path/"placement.tcl").write_text(layout.tcl())
    return graph


def verify(path, source):
    report = build.check_source(path, require_route=True)
    expected, deck, inventory = template(source)
    actual = Placement(path)
    Rows(actual)
    if (expected.instances != actual.instances or expected.fixed != actual.fixed
            or expected.rows != actual.rows or expected.ports != actual.ports
            or expected.tcl() != (path/"placement.tcl").read_text()
            or deck != (path/"source.spice").read_text()
            or any(expected.graph[k] != actual.graph[k] for k in expected.graph if k != "widths")
            or digest(path/"cells.lef") != digest(source/"cells.lef")):
        raise ValueError("changed quadrant placement, cells or connections")
    counts = Counter(actual.kind(i) for i in actual.instances)
    widths = {k: actual.lef[k][0]//460 for k in counts}
    area = audit.components(counts, widths)
    clearance = json.loads((path/"clearance.json").read_text())
    rc, sinks = extract((path/"routed.spef").read_text(), actual.graph["nets"])
    if (counts != inventory["counts"] or area != inventory["occupied_um2"]
            or clearance["violations_nm"] or clearance["instances"] != len(actual.instances)
            or report["router_violations"] or not report["routed"]
            or rc != json.loads((path/"rc.json").read_text())
            or sinks != json.loads((path/"sink_r.json").read_text())
            or any(digest(path/k) != v for k, v in report["sha256"].items())):
        raise ValueError("tile audit failed")
    return dict(report, clearance=clearance, occupied_um2=area, rail_loads=audit.rail_loads(actual.graph, rc))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("--inputs-only", action="store_true")
    a = p.parse_args()
    graph = inputs(a.dest, a.source)
    sys.path.insert(0, str(build.HERE))
    build.route(a.dest, graph, inputs_only=a.inputs_only, reserve=.10, iteration_reports=True)
    if not a.inputs_only:
        (a.dest/"audit.json").write_text(json.dumps(verify(a.dest, a.source), indent=2)+"\n")


if __name__ == "__main__":
    main()
