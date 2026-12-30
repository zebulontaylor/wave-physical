#!/usr/bin/env python3
"""Route the compact 2×2 tile with all pulse paths explicit in the netlist."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
SURF, ROOT = HERE.parent, HERE.parents[1]
BUILD = ROOT / "build/surfing/compact_route"
sys.path.insert(0, str(ROOT))

from surfing.compact.design import circuit
from surfing.grouping.group import Placement
from surfing.grouping.place import Rows, clear_gaps, optimize
from surfing.wires import build
from surfing.wires.report import digest

DATA = ("sand", "sbuf", "sxor", "sxor3", "smaj")
GENERATED = {"auto": "control", "tight": "narrow"}
FOLDED = {"folded": "cell_shrink", "trimmed": "relay_trim", "relay_and": "relay_trim"}
PROFILES = ("primary", "single", "short", "strong", "joined", "inset", *GENERATED)
LAYOUT = SURF / "layout"
DENSE = SURF / "dense"
AUTO = SURF / "autocell"


def check_drawn(profile, generated=AUTO):
    """Require the actual drawn cells and pin geometries used by the cell tests."""
    if profile in FOLDED:
        return check_library(SURF / FOLDED[profile] / f"{profile}.lef", DATA)
    if profile not in PROFILES:
        raise ValueError("unknown data cell profile")
    lef = (generated if profile in GENERATED else DENSE) / f"{profile}.lef"
    return check_library(lef, DATA)


def check_library(lef, names, *, interfaces=None):
    evidence = json.loads(lef.with_suffix(".json").read_text())
    if evidence["profile"] != lef.stem or evidence["abutment"]["items"] != 0:
        raise ValueError("wrong cell family or failed abutment array")
    for file in (lef, lef.with_suffix(".spice")):
        if digest(file) != evidence["sha256"][file.name]:
            raise ValueError(f"{file.name} differs from the measured cells")
    widths = {}
    build.read_macros(lef.read_text(), widths, names, interfaces=interfaces)
    for kind in names:
        row = evidence["cells"][kind]
        if (row["access_drc_errors"] or row["drc_errors"] or not row["mos_graph_match"]
                or not row["gds_roundtrip_match"]
                or round(widths[kind] * build.SITE, 4) != row["area_um2"]):
            raise ValueError(f"invalid cell geometry or device graph for {kind}")
    return lef


def generated_controls(deck, graph, ladder):
    """Map transistor widths to the masters used in the extracted deck."""
    physical = {name: kind for name, (kind, _) in graph["cells"].items()}
    for line in deck.lower().split(".control")[0].splitlines():
        if not line.startswith("x"):
            continue
        name, *_, kind, width = line.split()
        if kind not in ("inv", "surf_tap"):
            continue
        size = round(100*float(width.removeprefix("wn=")))
        stage = re.fullmatch(r"xb\d+_(neg|clk)(\d+)", name)
        if stage:
            index = int(stage[2]) - int(stage[1] == "clk")
            size = ladder[min(index, len(ladder)-1)]
        physical[name] = f"{kind}_{size:03d}"
    if set(physical.values()).intersection({"inv", "tree_inv", "surf_tap"}):
        raise ValueError("unsized generated support cell")
    return physical


def control_names(graph):
    if not graph.get("control_profile"):
        return build.SUPPORT
    return sorted({kind for kind in graph["physical_kinds"].values()
                   if kind.startswith(("inv_", "surf_tap_")) or kind == "surf_rx"})


def control_groups(graph):
    """Partition all active non-arithmetic masters by generated library."""
    tx = "surf_tx2" if graph["design"] == "dot4" else "surf_tx4"
    names = (*control_names(graph), tx)
    if graph["control_profile"] == "narrow":
        return {"narrow": names}
    groups = {"control": [], "weak": []}
    for kind in names:
        groups["weak" if kind in ("inv_050", "inv_055", "inv_095") else "control"].append(kind)
    return groups


def control_views(path, graph, deck, generated):
    graph.update(control_profile=GENERATED[graph["profile"]], ladder=[55, 55, 80, 95, 115])
    graph["physical_kinds"] = generated_controls(deck, graph, graph["ladder"])
    macros = []
    for lib, names in control_groups(graph).items():
        lef = check_library(generated/f"{lib}.lef", names)
        graph[f"{lib}_spice_sha256"] = digest(lef.with_suffix(".spice"))
        macros.extend(build.macro_text(lef.read_text(), name) for name in names)
    support = path / "controls.lef"
    support.write_text("\n".join(["VERSION 5.8 ;", *macros, "END LIBRARY\n"]))
    return support


def localize_gates(layout):
    """Move gates on legal rows while retaining every original tap and leaf assignment."""
    optimize(layout, shorten=True)
    rows = Rows(layout)
    for tap, (kind, pins) in layout.graph["cells"].items():
        if kind != "surf_tap":
            continue
        # Each tap drives two branch inputs, one of which can be a pad on a
        # pruned tree. Keep both close even when their footprints differ.
        children = sorted(k.split(":")[0] for k, role in layout.graph["nets"][pins["y"]].items()
                          if role == "input")
        if len(children) != 2 or layout.fixed.intersection(children):
            raise ValueError(f"unexpected tap loads at {tap}")
        x, y = layout.pin(tap + ":y")
        for child in children:
            rows.remove(child, *layout.instances[child][:2])
        width = sum(rows.width[child] for child in children)
        candidates = []
        for left, bottom, orient in rows.nearby(width, x-width//2, y-2720):
            for a, b in (children, children[::-1]):
                second = left + rows.width[a]
                cost = abs(left + width/2 - x) + abs(bottom + 2720 - y)
                movement = sum(abs(layout.instances[k][0] - pos) for k, pos in ((a, left), (b, second)))
                candidates.append((cost, movement, a, b, left, second, bottom, orient))
        _, _, a, b, left, second, bottom, orient = min(candidates)
        for k, pos in ((a, left), (b, second)):
            rows.add(k, pos, bottom)
            layout.instances[k] = (pos, bottom, orient)
    clear_gaps(layout)
    Rows(layout)


def localize(seed):
    layout = Placement(seed)
    localize_gates(layout)
    return layout.tcl()


def single_spine(graph):
    """Keep one timing ladder on adjacent rows through the centre of a dot."""
    mid = 10 + graph["core_um"]/2
    levels = sum(kind == "surf_tap" for kind, _ in graph["cells"].values())
    lines = ["set block [ord::get_db_block]"]
    for level in range(levels + 2):
        row = round(mid/build.HEIGHT) - (levels+2)//2 + level
        site = round(mid/build.PITCH) - 8
        orientation = "MX" if row % 2 else "R0"
        for suffix in (f"neg{level}", f"clk{level+1}", str(level)):
            inst = f"xb0_{suffix}"
            if level >= levels and suffix == str(level):
                continue
            kind = graph.get("physical_kinds", {}).get(inst, graph["cells"][inst][0])
            lines.extend([f"set gate [$block findInst {inst}]",
                          f"$gate setOrient {orientation}",
                          f"$gate setLocation {site*460} {row*5440}",
                          "$gate setPlacementStatus FIRM"])
            site += graph["widths"][kind]
    return "\n".join(lines) + "\n"


def inputs(path, topology, profile, utilization=.55, seed=None, design="tile", controls=False,
           generated=AUTO):
    lef = check_drawn(profile, generated)
    d = circuit(topology, 480, name=design)
    graph = build.connectivity(d["deck"])
    graph.update(topology=topology, profile=profile, design=d["name"], by_output=d["by_output"],
                 wn=d["wn"], tapered=d["tapered"], deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                 dense_spice_sha256=digest(lef.with_suffix(".spice")))
    if seed is not None:
        build.check_source(seed)
        graph["source_placement_sha256"] = digest(seed / "placed.def")
    path.mkdir(parents=True)
    (path / "source.spice").write_text(d["deck"])
    support = control_views(path, graph, d["deck"], generated) if controls else LAYOUT / "support.lef"
    tx_view = support if controls else LAYOUT / "alternate.lef"
    # The dense three-input parity cell supersedes the alternate library's XOR.
    tx = build.macro_text(tx_view.read_text(),
                          "surf_tx4" if design == "tile" else "surf_tx2")
    parity = build.macro_text(lef.read_text(), "sxor3")
    alternate = path / "masters.lef"
    alternate.write_text(f"VERSION 5.8 ;\n{tx}\n{parity}\nEND LIBRARY\n")
    build.write_inputs(path, graph, utilization, lef, support, alternate=alternate,
                       support_names=control_names(graph))
    if seed is None:
        spine = build.spine_positions if design == "tile" else single_spine
        (path / "spines.tcl").write_text(spine(graph))
    else:
        for name in ("graph.v", "cells.lef", "source.spice", "floorplan.tcl"):
            if digest(seed / name) != digest(path / name):
                raise ValueError(f"seed mismatch for {name}")
        (path / "placement.tcl").write_text(localize(seed))
    return graph


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("topology", choices=("cut2", "pruned"))
    p.add_argument("profile", choices=PROFILES)
    p.add_argument("--name")
    p.add_argument("--utilization", type=float, default=.55)
    p.add_argument("--inputs-only", action="store_true")
    args = p.parse_args()
    name = args.name or args.topology + "_" + args.profile
    if not re.fullmatch(r"[0-9a-zA-Z_-]+", name) or not .3 <= args.utilization <= .7:
        p.error("expected a build name and utilization from .30 to .70")
    dest = BUILD / name
    if dest.exists():
        p.error(f"{dest} exists")
    parameters = args.topology, args.profile, args.utilization
    if args.inputs_only:
        graph = inputs(dest, *parameters)
        print(dest, graph["cell_area_um2"], graph["counts"])
        return
    seed = BUILD / (name + "_seed")
    graph = inputs(seed, *parameters)
    build.route(seed, graph, place_only=True)
    graph = inputs(dest, *parameters, seed=seed)
    # The standalone wires driver loads its report by the sibling module name.
    sys.path.insert(0, str(build.HERE))
    build.route(dest, graph, reserve=.10)


if __name__ == "__main__":
    main()
