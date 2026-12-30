"""Compare weak timing paths before and after compact placement."""

import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.compact_route import route
from surfing.compact_route.squeeze import squeeze
from surfing.wires.report import digest, distribution, group

from .compact import timing
from .group import Placement, hpwl


# Follow the same aliases across placements, including the adders, weak
# assist pins and heavily loaded transmitters in compact_rc's two cuts.
PINS = ("f140", "f236", "f248", "f337", "f340", "f347", "f350", "f353", "f363",
        "f378", "f562", "f563", "f591", "f592", "f595", "f596", "f619", "f620")
DATA = tuple(f"{rail}{i}" for i in (142, 237, 249, 347, 595, 596) for rail in "tn")


def _extraction(path):
    report = json.loads((path/"results.json").read_text())
    if not report["routed"] or report["router_violations"]:
        raise ValueError(f"expected a clean signal route at {path}")
    files = ("graph.json", "placed.def", "source.spice", "cells.lef",
             "routed.spef", "rc.json", "sink_r.json")
    hashes = {name: digest(path/name) for name in files}
    if any(report["sha256"][k] != value for k, value in hashes.items()):
        raise ValueError(f"extraction inputs differ from {path/'results.json'}")
    return hashes, json.loads((path/"rc.json").read_text()), json.loads((path/"sink_r.json").read_text())


def measure(layout, deck, extracted=None):
    """Separate the net's full wire load from the resistance to each named sink."""
    graph = layout.graph
    pads = defaultdict(float)
    for line in deck.splitlines():
        if line.lower().startswith("cpad"):
            name, net, ground, size = line.lower().split()
            if graph["cells"][name][1]["a"] != net or ground != "0" or not size.endswith("f"):
                raise ValueError(f"changed padding on {net}")
            pads[net] += float(size[:-1])
    net_stats = {}
    groups = defaultdict(list)
    result = {}
    if extracted:
        hashes, rc, sink = _extraction(extracted)
        result["sha256"] = hashes
    for name, pins in graph["nets"].items():
        if len(pins) <= 1:
            continue
        span = hpwl([layout.pin(k) for k in pins])/1000
        row = {"span_um": span, "pad_ff": pads[name]}
        if extracted:
            row["wire_ff"] = rc[name]["cap_ff"]
        net_stats[name] = row
        kind = group(name)
        if kind == "data" and any(p.startswith("xtx") for p in pins):
            kind = "tx"
        if kind in ("leaf", "branch", "tap", "tx"):
            groups[kind].append(row)
    result["distribution"] = {kind: {k: distribution([r[k] for r in rows])
                                     for k in rows[0] if k != "pad_ff"}
                              for kind, rows in sorted(groups.items())}
    wires, paths = {}, {}
    for alias in PINS:
        leaf, pin = graph["branches"][alias]
        branch = graph["cells"]["x"+leaf][1]["in"]
        tap = graph["cells"]["x"+branch][1]["in"]
        path = {"tap": tap, "branch": branch, "leaf": leaf}
        wires.update({net: net_stats[net] for net in path.values()})
        if extracted:
            path["sink_ohm"] = {"tap": sink["x"+branch+":in"],
                                "branch": sink["x"+leaf+":in"], "leaf": sink[pin]}
        paths[alias] = path
    wires.update({k: net_stats[k] for k in DATA})
    result.update(paths=paths, wires=dict(sorted(wires.items())))
    return result


def compare(base, trial, *, reference=None, geometry_only=False):
    """Rebuild the data placement to isolate the change made by timing()."""
    layout = Placement(base)
    graph = json.loads((trial/"graph.json").read_text())
    if (graph["source_placement_sha256"] != digest(base/"placed.def")
            or graph["design"] != "tile" or graph["topology"] != "cut2"
            or graph["profile"] != "inset" or not graph["repacked"]
            or digest(base/"cells.lef") != digest(trial/"cells.lef")):
        raise ValueError("expected an inset tile and its repacked trial")
    raw = (base/"source.spice").read_text()
    result = dict(source=base.name, trial=trial.name, costs=graph["costs"],
                  area_um2=graph["cell_area_um2"],
                  original=measure(layout, raw, None if geometry_only else base))
    if reference:
        if (reference/"source.spice").read_text() != raw:
            raise ValueError("reference uses a different circuit")
        result["reference"] = reference.name
        result["reference_paths"] = measure(Placement(reference), raw, reference)
    scratch = route.ROOT/"build/surfing/grouping"
    scratch.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch) as folder:
        squeeze(layout, Path(folder), **graph["costs"])
    before = deepcopy(layout)
    result["data_placement"] = measure(before, raw)
    deck = timing(raw, layout)
    if deck != (trial/"source.spice").read_text() or layout.tcl() != (trial/"placement.tcl").read_text():
        raise ValueError("replay differs from saved placement or source deck")
    for key in ("cells", "nets", "branches", "ports", "cell_area_um2"):
        if graph[key] != layout.graph[key]:
            raise ValueError(f"changed {key}")
    moved = [k for k, v in layout.instances.items() if before.instances[k] != v]
    if any("_l" not in k or not k.startswith(("xp", "cpadp")) for k in moved):
        raise ValueError("non-leaf placement changed during timing pass")
    result["moved_leaf_drivers"] = sum(k.startswith("xp") for k in moved)
    result["moved_padding"] = sum(k.startswith("cpadp") for k in moved)
    result["reassigned_pins"] = sum(old != graph["branches"][k]
                                    for k, old in before.graph["branches"].items())
    if not geometry_only:
        final = Placement(trial)
        if any(getattr(layout, k) != getattr(final, k) for k in ("instances", "ports", "fixed")):
            raise ValueError("DEF differs from expected placement")
    result["regrouped"] = measure(layout, deck, None if geometry_only else trial)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--reference", type=Path, help="earlier route of the same circuit")
    parser.add_argument("--geometry-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(compare(args.base, args.trial, reference=args.reference,
                             geometry_only=args.geometry_only),
                     indent=2, allow_nan=False))
