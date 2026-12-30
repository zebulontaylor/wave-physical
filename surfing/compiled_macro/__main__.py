"""Generate parent-design views for a registered compile_io route without running OpenROAD."""

import argparse
import json
import os
from pathlib import Path
import subprocess

from surfing.registered_pvt.limits import SOURCES
from surfing.wires.report import digest
from . import abstract, parent, views


def compact(report):
    """Keep enough detail to compare rebuilds without archiving the full layout."""
    geom = report["geometry"]
    pins = report["pins"]

    def span(prefix, field, corner=None):
        values = [p[field] if not corner else p[field][corner]
                  for n, p in pins.items() if n.startswith(prefix)]
        return [min(values), max(values)]

    result = {k: v for k, v in report.items() if k not in ("geometry", "pins", "launch", "capture")}
    result.update(die_nm=geom["die_nm"], origin_grid_nm=geom["origin_grid_nm"],
                  supplies=geom["supplies"], reserved_met5_runs={k: len(v) for k, v in
                                                               geom["reserved_met5_nm"].items()},
                  launch_bits=len(report["launch"]), capture_bits=len(report["capture"]),
                  clock=pins["clk"], clear=pins["clear"],
                  data_input_tt_ff=span("ext", "input_ff", "tt"), output_wire_ff=span("out", "cap_ff"))
    return result


def export(route, graph, sky, out, rv32=False, latency=1):
    tech = sky / "sky130hd.tlef"
    source, g, rc = abstract.verified(route, graph, tech)
    view = abstract.geometry_view(route, tech, g)
    pins = views.loads(g, rc)
    macro = g["design"]
    ni, no = len(source["launch"]), len(source["capture"])
    w, h = view["die_nm"]
    footprint = round(w * h / 1e6, 6)
    files = {
        "macro.lef": views.lef(macro, view, g["ports"]),
        "macro.v": views.stub(macro, g["ports"]),
        "adapter.v": views.adapter(macro, ni, no),
    }
    for corner, entry in views.LIMITS.items():
        if entry["sha256"] != SOURCES[corner]["sha256"]:
            raise ValueError("unrecognized Liberty loads")
        files[f"{corner}.lib"] = views.liberty(macro, footprint, pins, corner)

    summary = dict(macro=macro, physical_cells=len(g["cells"]), cell_area_um2=g["cell_area_um2"],
                   footprint_um2=footprint, launch=source["launch"], capture=source["capture"],
                   pins=pins, geometry=view, timing_arcs=False, parent_power_connected=False,
                   lower_sha256=digest(graph), tech_sha256=digest(tech),
                   route_sha256={n: digest(route / n) for n in
                                 ("graph.json", "routed.def", "routed.spef", "execution.json", "audit.json")},
                   liberty_sha256={k: v["sha256"] for k, v in views.LIMITS.items()})
    if rv32:
        parent.prove_operation(source)
        files["link.tcl"] = (parent.HERE / "link.tcl").read_text()
        lib = sky / SOURCES["tt"]["file"]
        if digest(lib) != SOURCES["tt"]["sha256"]:
            raise ValueError("expected pinned TT Liberty")
    out.mkdir(parents=True)
    for name, body in files.items():
        (out / name).write_text(body)
    if rv32:
        mapped = parent.map_parent(out, macro, lib.resolve(), latency)
        summary["parent"] = mapped
        area = mapped["controller_cell_area_um2"]
        summary["total_cell_area_um2"] = round(area + g["cell_area_um2"], 6)
        summary["controller_plus_block_um2"] = round(area + footprint, 6)
    summary["views_sha256"] = {name: digest(out / name) for name in files}
    (out / "interface.json").write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n")
    small = compact(summary)
    small["interface_sha256"] = digest(out / "interface.json")
    (out / "summary.json").write_text(json.dumps(small, sort_keys=True, indent=2) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("route", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--rv32", action="store_true", help="prove ADD/SUB and map rv32_surf_retimed")
    parser.add_argument("--latency", type=int, help="parent capture index (default 1)")
    args = parser.parse_args()
    if not os.environ.get("SKY130HD"):
        parser.error("set SKY130HD to the OpenROAD test/sky130hd directory")
    if args.latency is not None and (not args.rv32 or args.latency < 1):
        parser.error("--latency requires --rv32 and a positive capture index")
    try:
        summary = export(args.route, args.graph, Path(os.environ["SKY130HD"]), args.out,
                         args.rv32, args.latency or 1)
    except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(summary["macro"], args.out / "interface.json")


if __name__ == "__main__":
    main()
