#!/usr/bin/env python3
"""Connect four mirrored copies of an extracted dot and route every net again."""

import argparse
from collections import Counter
from copy import copy
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.tile import circuit
from surfing.compact_route import route
from surfing.grouping.group import Placement, hpwl
from surfing.grouping.place import Rows
from surfing.wires import build
from surfing.wires.report import digest, group


def replicate(source, graph, instances):
    """Mirror four copies from a placed DEF or an in-memory dot placement.

    The output shares the source's read-only LEF. It owns the new tile rows,
    ports, fixed-cell set and instance coordinates. The tile graph receives
    its nominal core width in micrometres.
    """
    layout = copy(source) if isinstance(source, Placement) else Placement(source)
    if layout.graph["counts"].get("surf_tx2") != 32 or layout.graph["design"] != "dot4":
        raise ValueError("expected the extracted 32-input TX2 dot")
    x0, y0, _, sites, dx = layout.rows[0]
    x0, y0, sites, dx = map(int, (x0, y0, sites, dx))
    height = 5440
    nrows = len(layout.rows)
    if dx != 460 or nrows < 1:
        raise ValueError("unexpected site pitch")
    # Mirror on the power-grid repeat and an even row boundary, leaving
    # enough sites on the outside to avoid single-site gaps.
    half_width = math.ceil(sites*dx/27140)*27140
    half_rows = nrows + nrows%2
    edge = math.ceil(max((2*half_width+2*dx)/height, 2*half_rows+1))*height
    graph["core_um"] = edge/1000
    cy = y0 + half_rows*height
    cx = x0 + half_width
    die = edge+20000
    rows = [(str(x0), str(y0+i*height), ("N", "FS")[i % 2], str((edge+10000-x0)//dx), str(dx))
            for i in range((edge+10000-y0)//height)]
    if len(rows) < 2*half_rows or int(rows[0][3])*dx < 2*half_width+2*dx:
        raise ValueError("tile core is not aligned to the source rows")

    original, fixed = layout.instances, layout.fixed
    layout.instances, layout.fixed = {}, set()
    source_cells = layout.graph["cells"]
    layout.graph = graph
    layout.rows = rows
    for name, (bank, parent) in sorted(instances.items()):
        x, y, original_orient = original[parent]
        if graph["cells"][name][0] != source_cells[parent][0]:
            raise ValueError(f"template master changed for {name}")
        width, _, _ = layout.lef[layout.kind(name)]
        mirrored_x, mirrored_y = bank % 2, bank // 2
        if mirrored_x:
            x = 2*cx-x-width
        y = cy - (y-y0) - height if mirrored_y else cy + y-y0
        flip_x = int(original_orient in ("FN", "S")) ^ mirrored_x
        flip_y = int(original_orient in ("FS", "S")) ^ mirrored_y
        orient = ("N", "FN", "FS", "S")[2*flip_y+flip_x]
        layout.instances[name] = x, y, orient
        if parent in fixed:
            layout.fixed.add(name)
    Rows(layout)

    # Share each row's inputs from above or below, and each column's from
    # the left or right edge. Centre each group between its two branches.
    ports = {}
    for bit in range(16):
        x = cx + (2*bit-15)*dx + 230
        y = round((cy-340)/680)*680 + 340 + (2*bit-15)*680
        ports[f"d{bit}"] = "met2", x-70, die-485, x+70, die
        ports[f"d{bit+16}"] = "met2", x-70, 0, x+70, 485
        ports[f"d{bit+32}"] = "met3", 0, y-150, 800, y+150
        ports[f"d{bit+48}"] = "met3", die-800, y-150, die, y+150
    for bit in range(40):
        layer, a, b, c, d = layout.ports[f"q{bit%10}"]
        col, row = bit//10%2, bit//20
        preferred = ((a+c)//2 if layer == "met2" else
                     layout.pin(f"xrx{bit}:q")[0])
        if layer == "met2" and col:
            preferred = 2*cx - preferred
        y = 0 if row else die-485
        blocked = [(p[1]+p[3])//2 for p in ports.values() if p[0]=="met2" and p[2]==y]
        tracks = range(x0+dx//2+col*half_width, cx+col*half_width, dx)
        x = min((t for t in tracks if all(abs(t-k) >= dx for k in blocked)),
                key=lambda t: abs(t-preferred))
        ports[f"q{bit}"] = "met2", x-70, y, x+70, y+485
    # A block-level met3 clock port feeds all four roots. The source above
    # that port and its slew are outside this passive interconnect model.
    ports["clk"] = "met3", cx-400, cy+870, cx+400, cy+1170
    ports["clear"] = "met3", die-800, cy+14470, die, cy+14770
    layout.ports = ports
    if ports.keys() != graph["ports"].keys():
        raise ValueError("tile boundary pin inventory changed")
    return layout


def template(source):
    build.check_source(source, require_route=True)
    base = json.loads((source / "graph.json").read_text())
    if base["topology"] != "cut2" or base["design"] != "dot4":
        raise ValueError("the template must be a single dot")
    d = circuit(480, source=source)
    graph = build.connectivity(d["deck"])
    graph.update(design="tile", topology="local_tx2", profile=base["profile"], by_output=d["by_output"],
                 wn=d["wn"], tapered=d["tapered"], deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                 source_trial=source.name, source_placement_sha256=digest(source/"placed.def"),
                 source_spef_sha256=digest(source/"routed.spef"),
                 dense_spice_sha256=digest(route.check_drawn(base["profile"]).with_suffix(".spice")))
    if base.get("control_profile"):
        for key in ("control_profile", "ladder", "control_spice_sha256", "weak_spice_sha256",
                    "narrow_spice_sha256", "controls_spice_sha256"):
            if key in base:
                graph[key] = base[key]
        graph["physical_kinds"] = {k: base["physical_kinds"][local]
                                   for k, (_, local) in d["instances"].items()}
    layout = replicate(source, graph, d["instances"])
    if base.get("compacted"):
        from surfing.pack_rows.place import crop_tile
        crop_tile(layout)
    return layout, d["deck"]


def prepare(path, source):
    layout, deck = template(source)
    graph = layout.graph
    path.mkdir(parents=True)
    (path / "source.spice").write_text(deck)
    # The floorplan dimensions come from the four copies. Derive the
    # utilization target from their footprints before snapping to rows.
    base = json.loads((source / "graph.json").read_text())
    target = 4*base["cell_area_um2"] / graph["core_um"]**2
    build.write_inputs(path, graph, target, source/"layout.lef", source/"support.lef",
                       alternate=source/"alternate.lef", support_names=route.control_names(graph))
    if (graph["counts"] != {key: 4*n for key, n in base["counts"].items()}
            or digest(path / "cells.lef") != digest(source / "cells.lef")):
        raise ValueError("every master must match the dot and appear four times as often")
    (path / "placement.tcl").write_text(layout.tcl())
    return graph


def footprint(path):
    from surfing.compact_route.audit import components, spans
    actual = Placement(path)
    Rows(actual)
    graph = actual.graph
    source = path.with_name(graph["source_trial"])
    layout, raw = template(source)
    if (layout.instances != actual.instances or layout.fixed != actual.fixed
            or layout.ports != actual.ports or layout.tcl() != (path / "placement.tcl").read_text()
            or layout.rows != actual.rows or raw != (path / "source.spice").read_text()
            or any(layout.graph[k] != graph[k] for k in layout.graph if k != "widths")
            or digest(source / "cells.lef") != digest(path / "cells.lef")):
        raise ValueError("routed copies differ from the extracted template")
    def local_spans(placement, copies):
        result = Counter()
        for name, pins in placement.graph["nets"].items():
            if len(pins) < 2:
                continue
            kind = group(name)
            if kind in ("data", "spine", "leaf", "tap", "branch"):
                result[kind, hpwl([placement.pin(p) for p in pins])] += copies
        return result
    lengths = local_spans(actual, 1)
    if lengths != local_spans(Placement(source), 4):
        raise ValueError("internal data or pulse pin spans changed")
    counts = Counter(actual.kind(k) for k in actual.instances)
    widths = {kind: actual.lef[kind][0]//460 for kind in counts}
    if counts != graph["counts"] or any(graph["widths"][k] != w for k, w in widths.items()):
        raise ValueError("tile cell counts or widths differ from the placed masters")
    area = components(counts, widths)
    clearance = json.loads((path / "clearance.json").read_text())
    if (clearance["violations_nm"] or clearance["instances"] != len(actual.instances)
            or round(sum(area.values()), 4) != graph["cell_area_um2"]):
        raise ValueError("failed supply clearance or area check")
    sites = int(layout.rows[0][3])
    length = graph["core_um"]+20
    die = round(length*1000)
    if f"DIEAREA ( 0 0 ) ( {die} {die} ) ;" not in (path/"placed.def").read_text():
        raise ValueError("inconsistent die size")
    core = round(len(layout.rows)*sites*build.SITE, 4)
    details = {k: graph[k] for k in ("ladder", "control_profile", "control_spice_sha256",
                                    "weak_spice_sha256", "narrow_spice_sha256",
                                    "controls_spice_sha256") if k in graph}
    return dict(design="tile", topology=graph["topology"], profile=graph["profile"], seed=source.name,
                **details,
                counts=counts, widths=widths, occupied_um2=area, rows=len(layout.rows),
                sites_per_row=sites, cell_area_um2=graph["cell_area_um2"], clearance=clearance,
                placed_core_area_um2=core, utilization=round(graph["cell_area_um2"]/core, 7),
                nets=Counter(group(net) for net, pins in graph["nets"].items() if len(pins) > 1),
                matched_pin_spans=sum(lengths.values()),
                sink_pins=sum(len(pins)-1 for pins in graph["nets"].values()),
                placed_hpwl_um=spans(actual), die_um=[length, length],
                seed_sha256=graph["source_placement_sha256"], seed_spef_sha256=graph["source_spef_sha256"],
                deck_sha256=graph["deck_sha256"], dense_spice_sha256=graph["dense_spice_sha256"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--source", default="dot4_tight")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inputs-only", action="store_true")
    mode.add_argument("--place-only", action="store_true",
                      help="verify a placement template for independent interface routing")
    args = parser.parse_args()
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]+", k) for k in (args.name, args.source)):
        parser.error("invalid build name")
    source = route.BUILD / args.source
    path = route.BUILD / args.name
    graph = prepare(path, source)
    sys.path.insert(0, str(build.HERE))
    build.route(path, graph, inputs_only=args.inputs_only, place_only=args.place_only,
                reserve=.10, iteration_reports=True)
    if args.place_only:
        (path / "footprint.json").write_text(json.dumps(footprint(path), indent=2)+"\n")
    elif not args.inputs_only:
        from surfing.compact_route.audit import audit
        (path / "audit.json").write_text(json.dumps(audit(path), indent=2)+"\n")
        print(path / "audit.json")


if __name__ == "__main__":
    main()
