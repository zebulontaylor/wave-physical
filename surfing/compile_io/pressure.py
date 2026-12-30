"""Rank internal data and pulse loads before routing and after extraction."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import re

from surfing.compact_repairs import guides
from surfing.compile_rc import estimate_net
from surfing.compile_route import execute
from surfing.grouping.group import Placement, _geometry
from surfing.wires.report import digest, distribution, group


def planned(path):
    """Restrict the estimator to generated masters, which have a single access layer."""
    manifest = json.loads((path/"preflight.json").read_text())["sha256"]
    for name in ("graph.json", "cells.lef", "placement.tcl"):
        if digest(path/name) != manifest[name]:
            raise ValueError(f"modified placement input {name}")
    pins = Placement.__new__(Placement)
    pins.graph = json.loads((path/"graph.json").read_text())
    if pins.graph["topology"] != "compiled_registered":
        raise ValueError("expected a registered compiler layout")
    pins.ports = {}
    pins.lef = _geometry((path/"cells.lef").read_text().split("MACRO sky130_fd_sc_hd__", 1)[0])
    orient = {"R0":"N", "MX":"FS", "MY":"FN", "R180":"S"}
    instances = re.findall(r"^  (\w+) (\d+) (\d+) (R0|MX|MY|R180) FIRM$",
                           (path/"placement.tcl").read_text(), re.M)
    pins.instances = {name:(int(x),int(y),orient[o]) for name,x,y,o in instances}
    if len(instances) != len(pins.instances) or pins.instances.keys() != pins.graph["cells"].keys():
        raise ValueError("missing or repeated cell in registered placement")
    return pins


def grid_steps(boxes, pitch, die):
    """Count planar guide edges on all routing layers, including met1 in mixed regions."""
    _, edges = guides.expand(boxes, pitch, die)
    layers = Counter(guides.LAYERS[z] for _,_,z in edges)
    return dict(steps=len(edges), layer_steps=layers, planar_um=round(len(edges)*pitch/1000, 3))


def analyze(path, *, limit=4):
    """Report the heaviest wires by class without combining estimated and measured ranks."""
    if limit <= 0:
        raise ValueError("positive limit required")
    pins = planned(path)
    source = ["placement.tcl", "graph.json", "cells.lef", "preflight.json"]
    measured = (path/"audit.json").exists()
    rc = guides_by_net = None
    if measured:
        execute.verify(path)
        rc = json.loads((path/"rc.json").read_text())
        source.extend(["rc.json", "routed.spef", "audit.json"])
        name = "imported.guide" if (path/"imported.guide").is_file() else "route.guide"
        if (path/name).is_file():
            guides_by_net = guides.parse((path/name).read_text())
            if guides_by_net.keys() != rc.keys():
                raise ValueError("unexpected global guide inventory")
            die = [round(x*1000) for x in json.loads((path/"preflight.json").read_text())["die_um"]]
            pitch = Counter(min(c-a,d-b) for boxes in guides_by_net.values()
                            for a,b,c,d,_ in boxes).most_common(1)[0][0]
            source.append(name)
    families = {}
    for family in ("data", "branch", "leaf", "tap"):
        rows = []
        for net, terminals in pins.graph["nets"].items():
            if len(terminals) < 2 or group(net) != family:
                continue
            forecast = estimate_net(pins, net)
            row = dict(net=net, sinks=len(forecast["sinks"]),
                       estimated_um=round(forecast["length_um"], 3),
                       estimated_ff=round(forecast["cap_ff"], 6))
            if measured:
                row.update(extracted_ff=rc[net]["cap_ff"], max_res_ohm=rc[net]["max_res_ohm"])
                if guides_by_net is not None:
                    row["guide"] = grid_steps(guides_by_net[net], pitch, die)
            rows.append(row)
        family_result = families[family] = dict(nets=len(rows))
        for key in ["estimated_ff"] + (["extracted_ff"] if measured else []):
            family_result[key] = sorted(rows, key=lambda r:(-r[key], r["net"]))[:limit]
    return dict(stage="extracted" if measured else "placement", families=families,
                sha256={name:digest(path/name) for name in source})


def _pairs(control, trial, limit):
    """Retain both sets of worst loads so a moved bottleneck stays visible."""
    def indexed(rows):
        return {row["net"]:dict(rank=i, **row) for i, row in enumerate(rows, 1)}

    before, after = indexed(control), indexed(trial)
    if before.keys() != after.keys() or len(before) != len(control) or len(after) != len(trial):
        raise ValueError("mismatched or repeated signal net")
    if not before:
        return dict(nets=0)
    changes = {n:round(after[n]["extracted_ff"]-row["extracted_ff"], 6) for n,row in before.items()}
    selected = dict.fromkeys(row["net"] for row in control[:limit]+trial[:limit])
    return dict(nets=len(before), decreased=sum(x < 0 for x in changes.values()),
                increased=sum(x > 0 for x in changes.values()),
                control_ff=distribution([row["extracted_ff"] for row in control]),
                trial_ff=distribution([row["extracted_ff"] for row in trial]),
                heaviest=[dict(control=before[n], trial=after[n], delta_ff=changes[n]) for n in selected])


def compare(control, trial, *, limit=4):
    """Compare two extracted layouts with the same cells, pins, area and technology."""
    if limit <= 0:
        raise ValueError("positive limit required")

    def measured(path):
        if not (path/"audit.json").is_file():
            raise ValueError("a load comparison needs two extracted layouts")
        graph = json.loads((path/"graph.json").read_text())
        report = analyze(path, limit=len(graph["nets"]))
        graph.pop("source_placement_sha256", None)
        manifest = json.loads((path/"inputs.json").read_text())
        shared = (*execute.PLATFORM, "floorplan.tcl", "cells.lef", "graph.v", "source.spice", "logic.lib")
        return report, graph, {name:manifest[name] for name in shared}

    before, original, inputs = measured(control)
    after, candidate, other = measured(trial)
    if original != candidate or inputs != other:
        raise ValueError("control and trial differ in graph, floorplan, library or technology")
    return dict(control_sha256=before["sha256"], trial_sha256=after["sha256"], shared_sha256=inputs,
                families={name:_pairs(rows["extracted_ff"], after["families"][name]["extracted_ff"], limit)
                          for name,rows in before["families"].items()})


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--control", type=Path, help="pair measured loads with an earlier route of this graph")
    parser.add_argument("--limit", type=int, default=4)
    args = parser.parse_args()
    report = (compare(args.control, args.folder, limit=args.limit) if args.control
              else analyze(args.folder, limit=args.limit))
    print(json.dumps(report, indent=2, sort_keys=True))
