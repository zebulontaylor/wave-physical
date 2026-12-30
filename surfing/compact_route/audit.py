#!/usr/bin/env python3
"""Check compact tile placement, compare the routed loads and label every area term."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_route.route import (AUTO, BUILD, DATA, SURF, GENERATED, check_drawn,
                                        check_library, control_groups, generated_controls, localize)
from surfing.grouping.group import Placement, hpwl
from surfing.grouping.place import Rows
from surfing.wires import build
from surfing.wires.report import digest, distribution, extract, group


def components(counts, widths):
    """Account for each occupied row site, separating abstract load capacitors."""
    bucket = {**dict.fromkeys(DATA, "logic"),
              **dict.fromkeys(("surf_tx2", "surf_tx4", "surf_rx"), "io"),
              **dict.fromkeys(("surf_tap", "tree_inv", "inv"), "timing")}
    totals = Counter()
    for kind, n in counts.items():
        base = re.sub(r"^(inv|surf_tap)_\d{3}$", r"\1", kind)
        key = "pad" if re.fullmatch(r"pad[0-9]+", kind) else bucket[base]
        totals[key] += n * widths[kind]
    return {k: round(sites * build.SITE, 4) for k, sites in sorted(totals.items())}


def spans(layout):
    """Bound net lengths using the half perimeter of the pin bounding box."""
    by_group = defaultdict(list)
    for wire, pins in layout.graph["nets"].items():
        if len(pins) > 1:
            by_group[group(wire)].append(hpwl([layout.pin(p) for p in pins]) / 1000)
    return {k: distribution(v) for k, v in by_group.items()}


def placement(path):
    after = Placement(path)
    Rows(after)
    graph = after.graph
    if graph["topology"] == "local_tx2":
        from surfing.compact_route.repeat import footprint
        return footprint(path)
    if graph.get("compacted"):
        from surfing.pack_rows.route import footprint
        return footprint(path, after)
    if graph.get("padfree"):
        from surfing.padfree.route import footprint
        return footprint(path, after)
    seed = path.with_name(graph.get("source_trial", path.name + "_seed"))
    before = Placement(seed)
    if (seed / "placement.json").is_file() or (seed / "results.json").is_file():
        build.check_source(seed)
    else:
        # A checked placement can seed the next layout before extraction.
        for name, value in json.loads((seed / "inputs.json").read_text()).items():
            if not name.startswith("sky130hd.") and digest(seed / name) != value:
                raise ValueError(f"changed source {name}")
    shared = ["cells.lef", "logic.lib", "floorplan.tcl"]
    if graph.get("placement_algorithm") == "matched":
        from surfing.compact_route.matched import revised
        shared += ["source.spice", "graph.v"]
        changed = revised(seed)
        expected = changed.tcl()
        original = before.graph
        if graph["source_spef_sha256"] != digest(seed/"routed.spef"):
            raise ValueError("placement reference SPEF changed")
    elif graph.get("repacked"):
        from surfing.compact_route.refine import pack, output_risks
        guarded = "mirrored_outputs_nm" in graph
        revised, deck = pack(seed, guarded)
        if guarded and (output_risks(after, (path / "placed.def").read_text()) or
                        graph["mirrored_outputs_nm"] != revised.graph["mirrored_outputs_nm"]):
            raise ValueError("parity output access differs from the guarded placement")
        if deck != (path / "source.spice").read_text() or revised.instances != after.instances:
            raise ValueError("repacked coordinates or pulse assignments changed")
        expected = revised.tcl()
        original = revised.graph
    else:
        shared += ["source.spice", "graph.v"]
        expected = localize(seed)
        original = before.graph
    if expected != (path / "placement.tcl").read_text() or after.tcl() != expected:
        raise ValueError("DEF or placement commands differ from the optimized seed")
    if (before.rows != after.rows or before.ports != after.ports or
            any(original[k] != graph[k] for k in ("cells", "nets", "ports", "branches")) or
            any(digest(path / f) != digest(seed / f) for f in shared) or
            graph["source_placement_sha256"] != digest(seed / "placed.def")):
        raise ValueError("netlist, cells, ports or rows changed")
    lef = check_drawn(graph["profile"])
    if (graph["layout_sha256"] != digest(lef) or digest(path/"layout.lef") != digest(lef)
            or graph["dense_spice_sha256"] != digest(lef.with_suffix(".spice"))
            or graph["deck_sha256"] != digest(path/"source.spice")):
        raise ValueError("data gates or connections differ from the measured library")
    actual = (path/"cells.lef").read_text()
    for kind in DATA:
        if build.macro_text(actual, kind) != build.macro_text(lef.read_text(), kind):
            raise ValueError(f"{kind} changed when merging LEF views")
    clearance = json.loads((path / "clearance.json").read_text())
    if clearance["violations_nm"] or clearance["instances"] != len(after.instances):
        raise ValueError("incomplete or failed supply clearance check")
    counts = Counter(after.kind(k) for k in after.instances)
    widths = {k: after.lef[k][0] // 460 for k in counts}
    if counts != graph["counts"] or any(graph["widths"][k] != w for k, w in widths.items()):
        raise ValueError("DEF or LEF masters differ from floorplan inputs")
    area = components(counts, widths)
    cell = round(sum(area.values()), 4)
    sites, = {int(row[3]) for row in after.rows}
    core = round(len(after.rows) * sites * build.SITE, 4)
    die = re.search(r"^DIEAREA \( 0 0 \) \( (\d+) (\d+) \) ;$", (path / "placed.def").read_text(), re.M)
    if not die or cell != graph["cell_area_um2"]:
        raise ValueError("incorrect die coordinates or cell area")
    levels = Counter()
    for wire, pins in graph["nets"].items():
        if len(pins) > 1:
            levels[group(wire)] += 1
    guard = {key: graph[key] for key in ("mirrored_outputs_nm",) if key in graph}
    if graph.get("placement_algorithm"):
        guard.update(placement_algorithm=graph["placement_algorithm"],
                     seed_spef_sha256=graph["source_spef_sha256"])
    if graph.get("control_profile"):
        if graph["control_profile"] != GENERATED[graph["profile"]]:
            raise ValueError("arithmetic and supporting cell families differ")
        if generated_controls((path / "source.spice").read_text(), graph,
                              graph["ladder"]) != graph["physical_kinds"]:
            raise ValueError("physical drive strengths differ from selected pulse ladder")
        guard.update(control_profile=graph["control_profile"], ladder=graph["ladder"])
        for lib, names in control_groups(graph).items():
            support = AUTO / f"{lib}.lef"
            check_library(support, names)
            if digest(support.with_suffix(".spice")) != graph[f"{lib}_spice_sha256"]:
                raise ValueError(f"{lib} model changed")
            guard[f"{lib}_spice_sha256"] = graph[f"{lib}_spice_sha256"]
            for name in names:
                if build.macro_text(actual, name) != build.macro_text(support.read_text(), name):
                    raise ValueError(f"{name} differs from generated library")
    return dict(profile=graph["profile"], topology=graph["topology"], seed=seed.name, **guard,
                repacked=graph.get("repacked", False),
                changed_leaves=sum(before.graph["branches"][k][0] != row[0]
                                   for k, row in graph["branches"].items()),
                design=graph["design"], counts=counts, widths=widths, occupied_um2=area,
                cell_area_um2=cell, placed_core_area_um2=core, utilization=round(cell/core, 7),
                rows=len(after.rows), sites_per_row=sites, die_um=[int(v)/1000 for v in die.groups()],
                clearance=clearance, nets=levels, sink_pins=sum(len(v)-1 for v in graph["nets"].values()),
                seed_hpwl_um=spans(before), placed_hpwl_um=spans(after),
                seed_sha256=graph["source_placement_sha256"], deck_sha256=graph["deck_sha256"],
                dense_spice_sha256=graph["dense_spice_sha256"])


def rail_loads(graph, rc):
    """Separate transmitter wires from internal data rails."""
    pairs = defaultdict(dict)
    drivers = defaultdict(dict)
    for net, value in rc.items():
        if group(net) != "data":
            continue
        driver, = (p.split(":")[0] for p, role in graph["nets"][net].items() if role == "output")
        label = "tx" if graph["cells"][driver][0] in ("surf_tx2", "surf_tx4") else "logic"
        pairs[net[1:]][net[0]] = value["cap_ff"]
        drivers[label][net] = value["cap_ff"]
    expected = 512 if graph["design"] == "tile" else 128
    if len(drivers["tx"]) != expected or not all(p.keys() == {"n", "t"} for p in pairs.values()):
        raise ValueError("incomplete dual rail pairs")
    return dict(wire_ff={k: distribution(v.values()) for k, v in drivers.items()},
                worst_wire={k: max(v, key=v.get) for k,v in drivers.items()},
                pair_delta_ff=distribution(abs(p["n"] - p["t"]) for p in pairs.values()))


def audit(path):
    result = placement(path)
    routed = build.check_source(path, require_route=True)
    graph = json.loads((path / "graph.json").read_text())
    if any(digest(path / f) != value for f, value in routed["sha256"].items()):
        raise ValueError("changed route inputs or outputs")
    rc, sinks = extract((path / "routed.spef").read_text(), graph["nets"])
    if (not routed["routed"] or routed["router_violations"] or
            len(rc) != sum(result["nets"].values()) or len(sinks) != result["sink_pins"] or
            routed["placed_core_area_um2"] != result["placed_core_area_um2"] or
            json.loads((path / "rc.json").read_text()) != rc):
        raise ValueError("routed area, connectivity or parasitics changed")
    ref = SURF / "wires/fanout.json"
    result.update(rail_loads=rail_loads(graph, rc), fanout_sha256=digest(ref),
                  results_sha256=digest(path / "results.json"))
    if (path / "route.tcl").read_text() == build.route_script(True):
        result["iteration_reports"] = True
    result.update({k: routed[k] for k in ("routed", "router_violations", "openroad", "sha256",
                                         "statistics", "wire_length_um", "target_utilization")})
    result["routing_reserve"] = routed["routing_reserve"]
    result.update(routed_nets=routed["routed_nets"], physical_cells=routed["physical_cells"])
    return result


def diagnose(path, exit_code=None):
    """Save a placement and the residual DRC report without a routing pass."""
    from surfing.compact_route.refine import output_risks
    if (path / "results.json").is_file() or (path / "routed.spef").is_file():
        raise ValueError("use the route audit for an extracted layout")
    result = placement(path)
    layout = Placement(path)
    risks = output_risks(layout, (path / "placed.def").read_text())
    log = (path / "openroad.log").read_text()
    iterations = {}
    blocks = log.split("[INFO DRT-0195] Start ")[1:]
    for block in blocks:
        count = re.search(r"Number of violations = (\d+)\.", block)
        if count:
            iterations[re.match(r"\d+", block)[0]] = int(count[1])
            last = block[count.end():].split("[INFO DRT-0267]", 1)[0].strip().splitlines()
    if not iterations or ("[ERROR" not in log and not exit_code):
        raise ValueError("expected an unsuccessful router exit and a completed routing pass")
    step = list(iterations)[-1]
    report = path / "drc.rpt"
    if not report.is_file():
        report = path / f"drc.rpt-{step}.rpt"
    if not report.is_file() and exit_code:
        # A process killed before the final DRC report can establish a
        # violation count and layer from stdout, but no marker positions.
        files = ("graph.json", "source.spice", "inputs.json", "placed.def", "placement.tcl",
                 "cells.lef", "route.tcl", "openroad.log", "clearance.json")
        result.update(routed=False, interrupted=True, exit_code=exit_code,
                      drc_by_iteration=iterations, last_completed_drc=last,
                      started_iteration=int(re.match(r"\d+", blocks[-1])[0]),
                      residual=None, parity_stack_offsets_nm=risks,
                      sha256={f: digest(path / f) for f in files})
        return result
    residual = []
    for block in report.read_text().split("violation type: ")[1:]:
        kind, sources, bounds = block.strip().splitlines()
        pins = {}
        for net in re.findall(r"net:(\w+)", sources):
            for pin, direction in layout.graph["nets"].get(net, {}).items():
                if direction == "output":
                    pins[pin] = layout.kind(pin.split(":")[0])
        residual.append(dict(kind=kind, sources=sources.split()[1:], drivers=pins,
                             bbox_um=bounds.strip().removeprefix("bbox = ")))
    if not residual or iterations[step] != len(residual):
        raise ValueError("expected a failed run with a final DRC report")
    files = ("graph.json", "source.spice", "inputs.json", "placed.def", "placement.tcl",
             "cells.lef", "route.tcl", "openroad.log", "clearance.json", report.name)
    result.update(routed=False, interrupted="UTL-0013" in log or bool(exit_code),
                  drc_by_iteration=iterations, residual=residual, parity_stack_offsets_nm=risks,
                  sha256={f: digest(path / f) for f in files})
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name")
    check = p.add_mutually_exclusive_group()
    check.add_argument("--placement-only", action="store_true")
    check.add_argument("--diagnose", action="store_true")
    p.add_argument("--exit-code", type=int, help="observed exit status when a route was interrupted")
    args = p.parse_args()
    if not re.fullmatch(r"[0-9a-zA-Z_-]+", args.name):
        p.error("invalid build name")
    path = BUILD / args.name
    if args.diagnose:
        info, out = diagnose(path, args.exit_code), path / "diagnostic.json"
    elif args.placement_only:
        info, out = placement(path), path / "footprint.json"
    else:
        info, out = audit(path), path / "audit.json"
    out.write_text(json.dumps(info, indent=2) + "\n")
    print(out)
