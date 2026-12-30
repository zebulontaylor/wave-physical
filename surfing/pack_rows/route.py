#!/usr/bin/env python3
"""Route the pad-free dot on a smaller square floorplan."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_route import audit, route
from surfing.grouping.group import _geometry
from surfing.compact_repairs import route as repairs
from surfing.compact_route.refine import output_risks
from surfing.pack_rows.place import DY, MARGIN, compact
from surfing.padfree.route import template
from surfing.wires import build
from surfing.wires.report import digest, group


def resize(layout, view, names):
    """Keep cell centres within half a site. Pack each fixed pulse row as a unit."""
    masters = _geometry(view.read_text())
    fixed = defaultdict(list)
    for name, (x, y, orientation) in list(layout.instances.items()):
        kind = layout.kind(name)
        if kind not in names:
            continue
        old, height, pins = layout.lef[kind]
        new, new_height, new_pins = masters[kind]
        if new > old or new_height != height or pins.keys() != new_pins.keys():
            raise ValueError(f"incompatible replacement master {kind}")
        if name in layout.fixed:
            fixed[y].append((x, name, orientation, old, new))
        else:
            layout.instances[name] = (x+(old-new)//920*460, y, orientation)
    for y, row in fixed.items():
        row.sort()
        start = row[0][0]
        if row[-1][0]+row[-1][3]-start != sum(item[3] for item in row):
            raise ValueError("expected adjacent fixed pulse cells")
        x = start+sum(old-new for _, _, _, old, new in row)//920*460
        for _, name, orientation, _, new in row:
            layout.instances[name] = x, y, orientation
            x += new
    layout.lef.update({kind: masters[kind] for kind in names})


CONTROL = route.SURF / "io_shrink/controls.lef"


def remap(source, profile, io_shrink=False):
    """Select smaller physical masters without changing any signal connection."""
    layout, deck = template(source)
    data = source / "layout.lef"
    if profile in route.FOLDED:
        data = route.check_drawn(profile)
        resize(layout, data, route.DATA)
        layout.graph.update(profile=profile, dense_spice_sha256=digest(data.with_suffix(".spice")))
    if io_shrink:
        names = [*route.control_names(layout.graph), "surf_tx2"]
        resize(layout, route.check_library(CONTROL, names), names)
        layout.graph.pop("narrow_spice_sha256")
        layout.graph.update(control_profile="controls", controls_spice_sha256=digest(CONTROL.with_suffix(".spice")))
    return layout, deck, data


def prepare(path, source, edge, profile="tight", io_shrink=False):
    layout, deck, data = remap(source, profile, io_shrink)
    compact(layout, edge)
    graph = layout.graph
    path.mkdir(parents=True)
    (path / "source.spice").write_text(deck)
    target = sum(layout.lef[layout.kind(k)][0]*DY for k in layout.instances) / edge**2
    support = CONTROL if io_shrink else source / "support.lef"
    alternate = source / "alternate.lef"
    if io_shrink or profile in route.FOLDED:
        # The auxiliary view binds both the transmitter and the parity cell.
        tx = build.macro_text((support if io_shrink else alternate).read_text(), "surf_tx2")
        parity = build.macro_text(data.read_text(), "sxor3")
        alternate = path / "masters.lef"
        alternate.write_text(f"VERSION 5.8 ;\n{tx}\n{parity}\nEND LIBRARY\n")
    build.write_inputs(path, graph, target, data, support,
                       alternate=alternate, support_names=route.control_names(graph))
    if any(graph["widths"][layout.kind(k)]*460 != layout.lef[layout.kind(k)][0]
           for k in layout.instances):
        raise ValueError("layout and routing widths differ")
    (path / "placement.tcl").write_text(layout.tcl())
    return graph


def footprint(path, after):
    """Verify the measured floorplan against a fresh fit of the source placement."""
    graph = after.graph
    source = path.with_name(graph["source_trial"])
    io_shrink = graph["control_profile"] == "controls"
    before, deck, data = remap(source, graph["profile"], io_shrink)
    seed_hpwl = audit.spans(before)
    edge = round(graph["core_um"]*1000)
    compact(before, edge)
    lef = (path / "cells.lef").read_text()
    original = (CONTROL if io_shrink else source / "cells.lef").read_text()
    active = data.read_text()
    unchanged = ("physical_kinds", "ports", "cells", "nets", "branches", "source_placement_sha256",
                 "source_spef_sha256", "profile", "ladder", "control_profile", "deck_sha256",
                 "dense_spice_sha256", graph["control_profile"]+"_spice_sha256", "padfree", "compacted")
    if (deck != (path / "source.spice").read_text() or before.rows != after.rows or
            before.instances != after.instances or before.fixed != after.fixed or
            before.ports != after.ports or before.tcl() != (path / "placement.tcl").read_text() or
            route.generated_controls(deck, graph, graph["ladder"]) != graph["physical_kinds"] or
            any(before.graph[k] != graph[k] for k in unchanged)):
        raise ValueError("compacted placement, netlist or source hashes changed")
    counts = Counter(after.kind(k) for k in after.instances)
    widths = {k: after.lef[k][0] // 460 for k in counts}
    area = audit.components(counts, widths)
    clearance = json.loads((path / "clearance.json").read_text())
    placed = (path / "placed.def").read_text()
    die = edge + 2*MARGIN
    if (clearance["violations_nm"] or clearance["instances"] != len(after.instances)
            or counts != graph["counts"] or set(after.lef) != counts.keys()
            or "pad" in area or output_risks(after, placed)
            or f"DIEAREA ( 0 0 ) ( {die} {die} ) ;" not in placed
            or round(sum(area.values()), 4) != graph["cell_area_um2"]
            or any(widths[k] != graph["widths"][k] or
                   build.macro_text(lef, k) != build.macro_text(active if k in route.DATA else original, k) for k in counts)):
        raise ValueError("incorrect die, occupied area, master or supply clearance")
    sites, = {int(row[3]) for row in after.rows}
    core = round(len(after.rows) * sites * build.SITE, 4)
    return dict(design="dot4", topology="cut2", padfree=True, compacted=True, profile=graph["profile"],
                seed=source.name, seed_sha256=graph["source_placement_sha256"],
                seed_spef_sha256=graph["source_spef_sha256"], counts=counts, widths=widths,
                clearance=clearance, occupied_um2=area, cell_area_um2=graph["cell_area_um2"],
                placed_core_area_um2=core, utilization=round(graph["cell_area_um2"]/core, 7),
                rows=len(after.rows), sites_per_row=sites, die_um=[die/1000]*2,
                nets=Counter(group(k) for k, pins in graph["nets"].items() if len(pins)>1),
                sink_pins=sum(len(pins)-1 for pins in graph["nets"].values()),
                seed_hpwl_um=seed_hpwl, placed_hpwl_um=audit.spans(after),
                deck_sha256=digest(path / "source.spice"))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--source", default="dot4_tight", help="routed sibling trial name")
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--folded", dest="profile", action="store_const", const="folded",
                          help="use the smaller folded arithmetic masters")
    profiles.add_argument("--trimmed", dest="profile", action="store_const", const="trimmed",
                          help="use the folded layout with reduced relay drive")
    profiles.add_argument("--relay-and", dest="profile", action="store_const", const="relay_and",
                          help="reduce relay and AND drive and retain the folded majority gate")
    parser.set_defaults(profile="tight")
    parser.add_argument("--io-shrink", action="store_true",
                        help="use the smaller transmitter, receiver, pulse and inverter masters")
    parser.add_argument("--edge-nm", type=int, default=134000, help="nominal core width in nm")
    parser.add_argument("--repair-guides", action="store_true",
                        help="shorten data detours after global routing")
    parser.add_argument("--inputs-only", action="store_true")
    args = parser.parse_args()
    path = args.path
    graph = prepare(path, path.with_name(args.source), args.edge_nm, args.profile, args.io_shrink)
    sys.path.insert(0, str(build.HERE))
    script = build.route_script(iteration_reports=True)
    if args.repair_guides:
        marker = "report_wire_length -global_route -summary\n"
        if script.count(marker) != 1:
            raise ValueError("unexpected global routing script")
        for file in ("guides.py", "guides.tcl"):
            shutil.copyfile(repairs.HERE / file, path / file)
        script = script.replace(marker, marker+"source guides.tcl\n")
    build.route(path, graph, inputs_only=args.inputs_only, reserve=.10, custom_tcl=script)
    if not args.inputs_only:
        if args.repair_guides:
            repairs.verify(path)
        else:
            (path / "audit.json").write_text(json.dumps(audit.audit(path), indent=2)+"\n")


if __name__ == "__main__":
    main()
