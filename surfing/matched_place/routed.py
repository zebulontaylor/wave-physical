"""Check the frozen placement and compare both routed dot interconnects."""

from collections import Counter, defaultdict
import json
import re

from surfing.compact_repairs.compare import centerlines
from surfing.extracted.network import parse
from surfing.grouping.group import Placement
from surfing.pre_rc.estimate import predict
from surfing.pre_rc.guide import predict as guide
from surfing.wires.report import digest, distribution
from .estimate import loading, plan
from .preview import PREVIEW
from .profile import BASE, HERE


MATCHED = BASE.parent/"dot4_matched"


def validate():
    expected = json.loads((HERE/"plan.json").read_text())
    if plan() != expected:
        raise ValueError("changed placement prediction")
    control, candidate = Placement(BASE), Placement(MATCHED)
    if (digest(MATCHED/"placement.tcl") != expected["placement_tcl_sha256"]
            or digest(MATCHED/"graph.json") != expected["graph_sha256"]
            or candidate.tcl() != Placement(PREVIEW).tcl()):
        raise ValueError("expected identical placed and preview coordinates")
    if any(digest(BASE/k) != digest(MATCHED/k) for k in (
            "cells.lef", "source.spice", "floorplan.tcl", "graph.v", "logic.lib")):
        raise ValueError("expected identical cells, wiring and floorplan")
    for key in ("nets", "cells", "physical_kinds", "ladder", "branches", "cell_area_um2"):
        if control.graph[key] != candidate.graph[key]:
            raise ValueError(f"unexpected change to {key}")
    if control.rows != candidate.rows or control.ports != candidate.ports or control.fixed != candidate.fixed:
        raise ValueError("unexpected row, anchor or port change")


def neighbors(folder):
    """Sum individual OpenRCX coupling capacitors between each pair of nets."""
    nets = json.loads((folder/"graph.json").read_text())["nets"]
    _, caps = parse((folder/"routed.spef").read_text(), nets)
    owners = {pin: n for n, pins in nets.items() for pin in pins}
    loads = defaultdict(Counter)
    for a, b, cap in caps:
        if b == "0":
            continue
        na, nb = (owners.get(pin, pin.split(":")[0]) for pin in (a, b))
        loads[na][nb] += cap
        loads[nb][na] += cap
    return loads


def explain(reference, actual, coupling):
    """Price a length change at the original predicted fF per micron."""
    price = reference["cap_ff"]/reference["length_um"]
    repriced = price*actual["length_um"]
    if abs(sum(coupling.values())-actual["coupling_ff"]) > .00001:
        raise ValueError("coupling partners do not explain the SPEF total")
    return dict(length_error_ff=round(repriced-reference["cap_ff"], 5),
                remaining_error_ff=round(actual["cap_ff"]-repriced, 5),
                partner_count=len(coupling),
                strongest_partners_ff={n: round(c, 5) for n, c in coupling.most_common(3)})


def physical(folder):
    audit = json.loads((folder/"audit.json").read_text())
    if audit["router_violations"] or not audit["routed"]:
        raise ValueError("expected a complete clean route")
    rc = json.loads((folder/"rc.json").read_text())
    lengths = centerlines((folder/"routed.def").read_text())
    if lengths.keys() != rc.keys():
        raise ValueError("route and SPEF net inventories differ")
    for net, row in rc.items():
        row["length_um"] = lengths[net]/1000
    totals = loading(rc)
    estimates = predict(BASE if folder == BASE else PREVIEW)["rc"]
    partners = neighbors(folder)
    # These outliers emerged after routing. Keep them separate from the
    # targets selected before the detailed router ran.
    global_rc = guide(folder)["rc"]
    totals["observed"] = {}
    for n in ("p0_1_b1", "p0_2_l0", "p0_2_l5", "n149", "t149", "n190", "t190", "n89", "n92", "n99"):
        row = {k: round(value, 5) for k, value in rc[n].items()}
        row.update(explain(estimates[n], rc[n], partners[n]))
        for model, predicted in (("placed", estimates), ("guide", global_rc)):
            for key in ("length_um", "cap_ff"):
                row[model+"_"+key] = round(predicted[n][key], 5)
        totals["observed"][n] = row
    for n, target in totals["targets"].items():
        target.update(explain(estimates[n], rc[n], partners[n]))
    totals["absolute_rail_length_delta_um"] = distribution(
        abs(lengths[n]-lengths["n"+n[1:]])/1000 for n in lengths if n.startswith("t"))
    totals["markers"] = list(map(int, re.findall(
        r"\[INFO DRT-0199\] +Number of violations = (\d+)\.", (folder/"openroad.log").read_text())))
    totals["router_length_um"] = round(sum(audit["wire_length_um"].values()), 3)
    totals["def_centerlines_um"] = round(sum(lengths.values())/1000, 3)
    totals["spef_sha256"] = digest(folder/"routed.spef")
    for key in ("cell_area_um2", "placed_core_area_um2", "die_um", "routing_reserve", "openroad"):
        totals[key] = audit[key]
    return totals


def compare():
    validate()
    return dict(tight=physical(BASE), matched=physical(MATCHED))


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2, sort_keys=True, allow_nan=False))
