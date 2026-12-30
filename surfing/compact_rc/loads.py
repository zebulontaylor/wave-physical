"""Compare timing and data wire loads at their physical drivers."""

from argparse import ArgumentParser
from collections import defaultdict
import json
import math
from pathlib import Path
import re
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.deck import ROUTE, design, digest, select
from surfing.extracted.network import verify_route


def nominal(deck, graph):
    """Both half-capacitors of a tree branch belong to one physical net."""
    wires = defaultdict(float)
    pads = defaultdict(float)
    paths = {}
    branches = graph["branches"]

    def parent(node):
        return branches[node][0] if node in branches else node

    for line in deck.splitlines():
        if line.startswith(("Cwire", "Cb", "Cpad")):
            ident, node, ref, value = line.split()
            if ref != "0" or not value.endswith("f"):
                raise ValueError(f"expected grounded fF load at {ident}")
            dest = pads if ident.startswith("Cpad") else wires
            dest[parent(node)] += float(value[:-1])
        elif line.startswith("Rp"):
            ident, node, leaf, value = line.split()
            driver, pin = branches[leaf]
            if driver != node or pin in paths:
                raise ValueError(f"inconsistent branch {ident}")
            paths[pin] = float(value)
    if len(paths) != len(branches):
        raise ValueError("missing branch resistor")
    return wires, pads, paths


def driver_class(graph, net):
    key, = (pin for pin, direction in graph["nets"][net].items() if direction == "output")
    if ":" not in key:
        return "root_clock" if net == "clk" else "other_inputs"
    kind = graph["cells"][key.split(":")[0]][0]
    if kind == "tree_inv":
        return "branch" if re.search(r"_b\d+$", net) else "leaf"
    if kind == "inv":
        return "ladder"
    if kind == "surf_tap":
        return "tap"
    if kind in ("surf_tx4", "surf_tx2"):
        return "transmitter"
    if kind == "surf_rx":
        return "stored_output"
    return "logic"


def distribution(values):
    ordered = sorted(values)
    return dict(median=round(median(ordered), 6), p95=round(ordered[math.ceil(.95*len(ordered))-1], 6),
                maximum=round(ordered[-1], 6))


def report(route=ROUTE):
    d, graph = design(route)
    verify_route(route, d["deck"])
    rc = json.loads((route/"rc.json").read_text())
    sinks = json.loads((route/"sink_r.json").read_text())
    wires, pads, paths = nominal(d["deck"], graph)
    banks = defaultdict(list)
    for net in rc:
        banks[driver_class(graph, net)].append(net)
    if len(sinks) != sum(len(graph["nets"][net])-1 for net in rc):
        raise ValueError("unexpected sink accounting")

    def detail(net):
        pins = [key for key, role in graph["nets"][net].items() if role == "input"]
        return dict(net=net, sinks=len(pins), nominal_ff=round(wires[net], 6),
                    routed_ff=rc[net]["cap_ff"], padding_ff=round(pads[net], 6),
                    max_ohm=rc[net]["max_res_ohm"])

    summaries = {}
    for label, names in sorted(banks.items()):
        pins = [pin for net in names for pin, role in graph["nets"][net].items()
                if role == "input"]
        summaries[label] = dict(nets=len(names), pins=len(pins),
                                nominal_ff=distribution(wires[n] for n in names),
                                routed_ff=distribution(rc[n]["cap_ff"] for n in names),
                                nominal_path_ohm=distribution(paths.get(k, 0) for k in pins),
                                routed_path_ohm=distribution(sinks[k] for k in pins),
                                max_load=detail(max(names, key=lambda n: rc[n]["cap_ff"])))
    selection = select(d, graph, route) if d["name"] == "tile" and "tx_bits" not in d else {"selected":[]}
    gates = {n["id"]:n for n in d["graph"]["nodes"]}
    corridors = []
    for choice in selection["selected"]:
        carry = choice["carry"]
        products = gates[carry]["args"]
        transmit = {a for i in products for a in gates[i]["args"]}
        drivers = sorted(transmit | set(products) | {carry, carry+1})
        timing = {graph["branches"][f"f{(i//4)*4 if i<256 else i}"][0] for i in drivers}
        corridors.append(dict(**choice,
                              data=[detail(f"{r}{i}") for i in drivers for r in "tn"],
                              assist_leaves=[detail(n) for n in sorted(timing)]))
    return dict(route=route.name, graph_sha256=digest(route/"graph.json"),
                spef_sha256=digest(route/"routed.spef"), nets=len(rc), pins=len(sinks),
                pad_ff=round(sum(pads.values()), 6), banks=summaries, corridors=corridors)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--route", type=Path, default=ROUTE)
    print(json.dumps(report(parser.parse_args().route), indent=2, allow_nan=False))
