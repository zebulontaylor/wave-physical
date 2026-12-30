"""Remove the timing-tree capacitor footprints and reuse the active dot placement."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_route import audit, repeat, route
from surfing.grouping.group import Placement
from surfing.grouping.place import Rows
from surfing.wires import build
from surfing.wires.report import digest, group


def remove_pads(deck):
    """Drop only Cpad. The nominal tree wires and external Q loads stay intact."""
    return "".join(s for s in deck.splitlines(keepends=True) if not s.startswith("Cpad"))


def template(source):
    """Keep the routed pulse assignments and every active pin in place."""
    build.check_source(source, require_route=True)
    before = Placement(source)
    g = before.graph
    if (g["design"], g["profile"], g.get("control_profile")) != ("dot4", "tight", "narrow"):
        raise ValueError("expected a generated Tight dot")
    deck = remove_pads((source / "source.spice").read_text())
    active = build.connectivity(deck)
    pads = {k for k, kind in g["physical_kinds"].items() if kind.startswith("pad")}
    if (len(pads) != 28 or len(active["cells"]) != 387 or
            active["cells"] != {k: v for k, v in g["cells"].items() if k not in pads} or
            any(k not in before.instances for k in pads)):
        raise ValueError("expected 387 unchanged active instances and 28 pads")
    for k in pads:
        del before.instances[k]
        del g["physical_kinds"][k]
    before.fixed -= pads
    g.pop("repacked", None)
    g.pop("costs", None)
    g.pop("placement_algorithm", None)
    g.update(active)
    g.update(padfree=True, source_trial=source.name,
             source_placement_sha256=digest(source / "placed.def"),
             source_spef_sha256=digest(source / "routed.spef"),
             deck_sha256=sha256(deck.encode()).hexdigest())
    Rows(before)
    return before, deck


def prepare(path, source):
    layout, deck = template(source)
    graph = layout.graph
    path.mkdir(parents=True)
    (path / "source.spice").write_text(deck)
    build.write_inputs(path, graph, graph["target_utilization"], source / "layout.lef",
                       source / "support.lef", alternate=source / "alternate.lef",
                       support_names=route.control_names(graph))
    if digest(path / "floorplan.tcl") != digest(source / "floorplan.tcl"):
        raise ValueError("the die or core changed")
    (path / "placement.tcl").write_text(layout.tcl())
    return graph


def footprint(path, after):
    """Compare the DEF and active macros with the padded placement before auditing RC."""
    graph = after.graph
    source = path.with_name(graph["source_trial"])
    before, deck = template(source)
    lef = (path / "cells.lef").read_text()
    original = (source / "cells.lef").read_text()
    if (deck != (path / "source.spice").read_text() or before.rows != after.rows or
            before.instances != after.instances or before.fixed != after.fixed or
            before.ports != after.ports or before.tcl() != (path / "placement.tcl").read_text() or
            digest(path / "floorplan.tcl") != digest(source / "floorplan.tcl") or
            route.generated_controls(deck, graph, graph["ladder"]) != graph["physical_kinds"] or
            any(before.graph[k] != graph[k] for k in (
                "ports", "cells", "nets", "branches", "physical_kinds", "ladder", "core_um",
                "deck_sha256", "source_placement_sha256", "source_spef_sha256"))):
        raise ValueError("active placement, netlist or source hashes changed")
    counts = Counter(after.kind(k) for k in after.instances)
    widths = {k: after.lef[k][0] // 460 for k in counts}
    area = audit.components(counts, widths)
    clearance = json.loads((path / "clearance.json").read_text())
    if (clearance["violations_nm"] or clearance["instances"] != len(after.instances)
            or counts != graph["counts"] or set(after.lef) != counts.keys() or "pad" in area
            or any(graph["widths"][k] != width for k, width in widths.items())
            or round(sum(area.values()), 4) != graph["cell_area_um2"]
            or any(build.macro_text(lef, k) != build.macro_text(original, k) for k in counts)):
        raise ValueError("active master, occupied area or supply clearance changed")
    sites, = {int(row[3]) for row in after.rows}
    core = round(len(after.rows) * sites * build.SITE, 4)
    return dict(design="dot4", topology="cut2", padfree=True, profile=graph["profile"],
                seed=source.name, seed_sha256=graph["source_placement_sha256"],
                seed_spef_sha256=graph["source_spef_sha256"], counts=counts, widths=widths,
                clearance=clearance, occupied_um2=area, cell_area_um2=graph["cell_area_um2"],
                placed_core_area_um2=core, utilization=round(graph["cell_area_um2"]/core, 7),
                rows=len(after.rows), sites_per_row=sites, die_um=[graph["core_um"]+20]*2,
                nets=Counter(group(k) for k, pins in graph["nets"].items() if len(pins)>1),
                sink_pins=sum(len(pins)-1 for pins in graph["nets"].values()),
                placed_hpwl_um=audit.spans(after), deck_sha256=digest(path / "source.spice"))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--source", default="dot4_tight", help="routed sibling trial name")
    parser.add_argument("--tile", action="store_true")
    parser.add_argument("--inputs-only", action="store_true")
    args = parser.parse_args()
    path = args.path
    source = path.with_name(args.source)
    if args.tile:
        if not json.loads((source / "graph.json").read_text()).get("padfree"):
            parser.error("replicate a pad-free dot")
        graph = repeat.prepare(path, source)
    else:
        graph = prepare(path, source)
    sys.path.insert(0, str(build.HERE))
    build.route(path, graph, inputs_only=args.inputs_only, reserve=.10, iteration_reports=True)
    if not args.inputs_only:
        (path / "audit.json").write_text(json.dumps(audit.audit(path), indent=2)+"\n")


if __name__ == "__main__":
    main()
