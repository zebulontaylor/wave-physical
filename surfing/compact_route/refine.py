#!/usr/bin/env python3
"""Repack the same tile around its transmitters, or route one independent dot."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_route import route
from surfing.compact_route.squeeze import squeeze, stats
from surfing.grouping.compact import timing, reapply
from surfing.grouping.group import Placement
from surfing.grouping.place import Rows
from surfing.wires import build
from surfing.wires.report import digest

COSTS = {
    "tile": dict(tx=62, logic=53, leaf=.20, passes=180, fill=.72),
    "dot4": dict(tx=42, logic=42, leaf=.30, passes=180, fill=.71),
}
PROFILES = ("inset", *route.GENERATED)


def regenerate(folder, profile, controls):
    """Run cell synthesis in a new build and pass those exact outputs to OpenROAD."""
    folder.mkdir(parents=True)
    libraries = [profile]
    if controls:
        libraries.extend(["control", "weak"] if profile == "auto" else ["narrow"])
    for lib in libraries:
        subprocess.run([sys.executable, "-B", route.AUTO/"generate.py", "--example", lib,
                        "--out", folder], check=True)
        for suffix in ("json", "lef", "spice"):
            name = f"{lib}.{suffix}"
            source = folder/lib/name
            if suffix != "json" and digest(source) != digest(route.AUTO/name):
                raise ValueError(f"{name} differs from the measured library")
            shutil.copyfile(source, folder/name)
    return folder


def output_risks(layout, placement):
    """Identify false-rail parity outputs next to a met3 power via stack.

    Keep 300 nm for metal spacing plus 165 nm for a signal landing past
    each end of the 330 nm power patch. A detour onto the nearest met3
    track can place the via within this horizontal band of an adjacent rail.
    """
    patches = {}
    pattern = r"NEW met3 330 \+ SHAPE DRCFILL \( (\d+) (\d+) \) \( (\d+) (\d+) \)"
    for coords in re.findall(pattern, placement):
        left, y, right, end = map(int, coords)
        if y != end or left >= right:
            raise ValueError("expected horizontal power patches")
        patches.setdefault(y, []).append((left, right))
    if not patches:
        raise ValueError("missing met3 power patches")
    risks = {}
    for name, (_, y, orient) in layout.instances.items():
        if layout.kind(name) != "sxor3":
            continue
        x, pin_y = layout.pin(name + ":yf")
        rail = y if orient in ("FS", "S") else y + layout.lef["sxor3"][1]
        # Access centred on the second met3 track already has a complete
        # routing track between the signal and the edge of the cell.
        if abs(pin_y - rail) >= 1020:
            continue
        for left, right in patches[rail]:
            if left-465 < x < right+465:
                risks[name] = x - (left + right)//2
    return risks


def clear_outputs(layout, placement):
    """Mirror on the same legal site. Never change a pin or obstruction."""
    risks = output_risks(layout, placement)
    mirror = {"N": "FN", "FN": "N", "FS": "S", "S": "FS"}
    for name in risks:
        if name in layout.fixed:
            raise ValueError(f"fixed output cannot move away from power patch at {name}")
        x, y, orient = layout.instances[name]
        layout.instances[name] = x, y, mirror[orient]
    if output_risks(layout, placement):
        raise ValueError("neither orientation clears the parity output")
    return risks


def pack(source, guard=False):
    layout = Placement(source)
    graph = layout.graph
    design = graph["design"]
    if (source / "spines.tcl").is_file():
        route.localize_gates(layout)
    costs = COSTS[design].copy()
    if design == "tile" and graph["target_utilization"] < .55:
        costs["fill"] = .64
    with TemporaryDirectory() as temp:
        squeeze(layout, Path(temp), **costs)
    graph["costs"] = costs
    raw = (source / "source.spice").read_text()
    deck = timing(raw, layout)
    if guard:
        graph["mirrored_outputs_nm"] = clear_outputs(layout, (source / "placed.def").read_text())
    if reapply(raw, graph) != deck:
        raise ValueError("inconsistent pulse reassignment")
    Rows(layout)
    return layout, deck


def prepare(dest, source, guard=False):
    base = json.loads((source / "graph.json").read_text())
    raw = (source / "source.spice").read_text()
    if (raw != route.circuit("cut2", 480, name=base["design"])["deck"]
            or base["profile"] not in PROFILES or base["topology"] != "cut2"
            or digest(route.check_drawn(base["profile"])) != base["layout_sha256"]):
        raise ValueError("expected a measured cut2 placement")
    layout, deck = pack(source, guard)
    graph = layout.graph
    if any(base["nets"][k] != v for k, v in graph["nets"].items() if k[0] in "tn"):
        raise ValueError("data rail connectivity changed")
    # Restore SPICE port order after reading the sorted placement manifest.
    graph.update(build.connectivity(deck))
    graph.update(source_trial=source.name, source_placement_sha256=digest(source/"placed.def"),
                 deck_sha256=sha256(deck.encode()).hexdigest(), repacked=True)
    dest.mkdir(parents=True)
    (dest / "source.spice").write_text(deck)
    build.write_inputs(dest, graph, base["target_utilization"], source/"layout.lef",
                       source/"support.lef", alternate=source/"alternate.lef",
                       support_names=route.control_names(graph))
    for name in ("cells.lef", "floorplan.tcl", "logic.lib"):
        if digest(source/name) != digest(dest/name):
            raise ValueError(f"unexpected change to {name}")
    (dest / "placement.tcl").write_text(layout.tcl())
    print("Repacked pin spans (um)", stats(layout), flush=True)
    return graph


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name")
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--source", help="reuse an existing placement")
    choice.add_argument("--dot4", action="store_true", help="start a fresh dot with 32 transmitters")
    choice.add_argument("--tile", action="store_true", help="route a new tile with guarded pin access")
    p.add_argument("--profile", choices=PROFILES, help="data cells for a fresh placement (default inset)")
    p.add_argument("--controls", action="store_true", help="use generated timing and I/O cells")
    p.add_argument("--regenerate", action="store_true", help="synthesize fresh views from SPICE first")
    p.add_argument("--iteration-reports", action="store_true", help="save intermediate DRC markers")
    p.add_argument("--guard-outputs", action="store_true", help="mirror parity cells near power vias")
    p.add_argument("--inputs-only", action="store_true")
    args = p.parse_args()
    if args.source and (args.profile or args.controls):
        p.error("--source reuses the original placement's library")
    if (args.controls or args.regenerate) and args.profile not in route.GENERATED:
        p.error("--controls and --regenerate require --profile auto or --profile tight")
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]+", key) for key in (args.name, args.source or "seed")):
        p.error("invalid build name")
    dest = route.BUILD / args.name
    if dest.exists():
        p.error(f"{dest} exists")
    if args.dot4 or args.tile:
        source = dest.with_name(dest.name + "_seed")
        views = route.AUTO
        if args.regenerate:
            views = regenerate(dest.with_name(dest.name + "_cells"), args.profile, args.controls)
        graph = route.inputs(source, "cut2", args.profile or "inset",
                             design="tile" if args.tile else "dot4",
                             utilization=.46 if args.tile else .55, controls=args.controls,
                             generated=views)
        if args.inputs_only:
            print(source, graph["cell_area_um2"])
            return
        build.route(source, graph, place_only=True)
    else:
        source = route.BUILD / args.source
    graph = prepare(dest, source, args.guard_outputs or args.tile)
    sys.path.insert(0, str(build.HERE))
    build.route(dest, graph, inputs_only=args.inputs_only, reserve=.10,
                iteration_reports=args.iteration_reports)
    if not args.inputs_only:
        from surfing.compact_route.audit import audit
        (dest / "audit.json").write_text(json.dumps(audit(dest), indent=2) + "\n")
        print(dest / "audit.json")


if __name__ == "__main__":
    main()
