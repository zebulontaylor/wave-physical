"""Place and route an independently scheduled dot with its assigned pulse masters."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from surfing.compact_rc.deck import GENERATED
from surfing.compact_route import audit, refine, route
from surfing.factor_graph.circuit import VARIANTS, circuit
from surfing.wires import build
from surfing.wires.report import digest


def inputs(path, variant, utilization=.55):
    d, graph, inventory = circuit(variant)
    path.mkdir(parents=True)
    (path/"source.spice").write_text(d["deck"])
    logic = route.check_drawn(graph["profile"])
    support = route.AUTO/"narrow.lef"
    tx = build.macro_text(support.read_text(), "surf_tx2")
    parity = build.macro_text(logic.read_text(), "sxor3")
    alternate = path/"masters.lef"
    alternate.write_text(f"VERSION 5.8 ;\n{tx}\n{parity}\nEND LIBRARY\n")
    build.write_inputs(path, graph, utilization, logic, support, alternate=alternate,
                       support_names=route.control_names(graph))
    if any(graph[k] != inventory[k] for k in ("counts", "cell_area_um2")):
        raise ValueError("wrong master inventory")
    return graph


def seed_tcl(graph):
    # Pad-free taps can drive just one branch. Use the central fixed spine
    # and the rail-span optimizer without the two-branch pairing step.
    script = build.route_script()
    mark = "if {[file exists spines.tcl]} {source spines.tcl}"
    if script.count(mark) != 1:
        raise ValueError("unexpected placement script")
    return script.replace(mark, route.single_spine(graph))


def repack(dest, source):
    build.check_source(source)
    base = json.loads((source/"graph.json").read_text())
    d, _, _ = circuit(base["topology"])
    if (source/"source.spice").read_text() != d["deck"]:
        raise ValueError("wrong source deck")
    layout, deck = refine.pack(source, guard=True)
    graph = layout.graph
    graph.update(build.connectivity(deck))
    if any(base["nets"][k] != v for k, v in graph["nets"].items() if k[0] in "tn"):
        raise ValueError("changed dual rails")
    graph.update(source_trial=source.name, source_placement_sha256=digest(source/"placed.def"),
                 deck_sha256=sha256(deck.encode()).hexdigest(), repacked=True)
    dest.mkdir(parents=True)
    (dest/"source.spice").write_text(deck)
    build.write_inputs(dest, graph, base["target_utilization"], source/"layout.lef",
                       source/"support.lef", alternate=source/"alternate.lef",
                       support_names=route.control_names(graph))
    for name in ("cells.lef", "logic.lib", "floorplan.tcl"):
        if digest(dest/name) != digest(source/name):
            raise ValueError(f"changed {name}")
    (dest/"placement.tcl").write_text(layout.tcl())
    return graph


def read_repacked(path, graph):
    """Read the optimized coordinates and verify the seed boundary and spine."""
    from surfing.grouping.group import Placement
    from surfing.grouping.place import Rows

    if graph.get("repacked") is not True or graph["design"] != "dot4":
        raise ValueError("expected a repacked dot")
    hashes = json.loads((path/"inputs.json").read_text())
    for name in ("graph.json", "source.spice", "placement.tcl", "cells.lef", "floorplan.tcl"):
        if digest(path/name) != hashes[name]:
            raise ValueError(f"changed route input {name}")
    source = path.with_name(graph["source_trial"])
    build.check_source(source)
    layout = Placement(source)
    if (digest(source/"placed.def") != graph["source_placement_sha256"]
            or digest(source/"cells.lef") != hashes["cells.lef"]
            or digest(source/"floorplan.tcl") != hashes["floorplan.tcl"]
            or layout.graph["physical_kinds"] != graph["physical_kinds"]):
        raise ValueError("different seed geometry")
    commands = (path/"placement.tcl").read_text()
    orientations = {"R0": "N", "MX": "FS", "MY": "FN", "R180": "S"}
    for name, x, y, orient in re.findall(
            r"^  (\w+) (\d+) (\d+) (\w+) (?:PLACED|FIRM)$", commands, re.M):
        location = int(x), int(y), orientations[orient]
        if name in layout.fixed and layout.instances[name] != location:
            raise ValueError("moved fixed timing spine")
        layout.instances[name] = location
    if layout.instances.keys() != graph["cells"].keys() or layout.tcl() != commands:
        raise ValueError("changed cell order, boundary or placement commands")
    layout.graph = graph
    Rows(layout)
    return layout


def predict_layout(layout, cell_um2):
    """Predict grounded loads for an optimized or compacted placement."""
    from surfing.pre_rc.estimate import DEFAULT, estimate_net

    sites = int(layout.rows[0][3])
    core = round(len(layout.rows)*sites*build.SITE, 4)
    placement = dict(core_um=layout.graph["core_um"], rows=len(layout.rows), sites_per_row=sites,
                     placed_core_area_um2=core, utilization=round(cell_um2/core, 7),
                     commands_sha256=sha256(layout.tcl().encode()).hexdigest())
    model = json.loads(DEFAULT.read_text())
    rc, sinks = {}, {}
    for net, pins in layout.graph["nets"].items():
        if len(pins) > 1:
            rc[net], paths = estimate_net(layout, net, model)
            if sinks.keys() & paths.keys():
                raise ValueError("duplicate sink in predicted wiring")
            sinks.update(paths)
    return dict(rc=rc, sink_r=sinks), placement


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("variant", choices=VARIANTS)
    p.add_argument("dest", type=Path)
    p.add_argument("--utilization", type=float, default=.55)
    p.add_argument("--resume", action="store_true", help="reuse the sibling seed placement")
    step = p.add_mutually_exclusive_group()
    step.add_argument("--inputs-only", action="store_true")
    step.add_argument("--place-only", action="store_true")
    a = p.parse_args()
    source = a.dest.with_name(a.dest.name+"_seed")
    if not .3 <= a.utilization <= .7 or a.dest.exists() or source.exists() != a.resume:
        p.error("use a fresh path, or --resume with an existing seed, at 30–70% utilization")
    if a.resume:
        g = json.loads((source/"graph.json").read_text())
        if g["topology"] != a.variant or g["target_utilization"] != a.utilization:
            p.error("different seed variant or utilization")
    else:
        g = inputs(source, a.variant, a.utilization)
        build.route(source, g, inputs_only=a.inputs_only, place_only=True, custom_tcl=seed_tcl(g))
    if a.inputs_only or a.place_only:
        return
    graph = repack(a.dest, source)
    sys.path.insert(0, str(build.HERE))
    build.route(a.dest, graph, reserve=.10, iteration_reports=True)
    if graph["profile"] == "folded":
        # The generic route generator lists only families it can regenerate.
        # Use the folded deck's measured support family for the audit.
        support, = GENERATED["folded"]
        audit.GENERATED.setdefault("folded", support)
    results = audit.audit(a.dest)
    (a.dest/"audit.json").write_text(json.dumps(results, indent=2)+"\n")


if __name__ == "__main__":
    main()
