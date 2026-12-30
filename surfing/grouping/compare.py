"""Compare a reference placement to its regrouped layout and optional reroute."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path

from surfing.wires.report import digest, distribution, group

from .group import Placement, assignment, hpwl
from .place import Rows, optimize


def apply(layout, mapping):
    """Apply a permutation to the physical graph independently of SPICE parsing."""
    graph = layout.graph
    branches = graph["branches"]
    if set(mapping.values()) != set(mapping) or set(mapping) != {
            wire for wire in branches if wire.startswith("f")}:
        raise ValueError("incomplete fast-pin permutation")
    before = Counter(src for src, _ in branches.values())
    assignments = {new: branches[old][0] for old, new in mapping.items()}
    for wire, leaf in assignments.items():
        old, sink = branches[wire]
        if leaf.rsplit("_", 1)[0] != old.rsplit("_", 1)[0]:
            raise ValueError(f"{wire} changed spine or level")
        inst, pin = sink.split(":")
        if pin not in ("fast", "launch") or graph["cells"][inst][1][pin] != old:
            raise ValueError(f"invalid sink {sink}")
        branches[wire] = [leaf, sink]
        graph["cells"][inst][1][pin] = leaf
        graph["nets"][leaf][sink] = graph["nets"][old].pop(sink)
    if Counter(src for src, _ in branches.values()) != before:
        raise ValueError("changed tree fanout")


def categories(graph):
    nets = defaultdict(list)
    for wire, pins in graph["nets"].items():
        if len(pins) == 1:
            continue
        name = group(wire)
        if name == "leaf" and not any(pin.endswith((":fast", ":launch")) for pin in pins):
            name = "pad_only"
        if name == "data":
            # A shared transmitter can drive four rail pairs from one launch pin.
            driver, = (key.split(":")[0] for key, d in pins.items() if d == "output")
            conn = graph["cells"][driver][1]
            leaf = conn["launch"] if "launch" in conn else conn["fast"]
            level = int(leaf.split("_")[1])
            nets[f"level_{level}" if level < 3 else "later_data"].append(wire)
        nets[name].append(wire)
    return nets


def stats(values):
    return {**distribution(values), "total": round(sum(values), 5)}


def metrics(layout, route=None):
    nets = layout.graph["nets"]
    groups = categories(layout.graph)
    results = {"hpwl_um": {label: stats([hpwl([layout.pin(k) for k in nets[n]])/1000
                                         for n in wires]) for label, wires in sorted(groups.items())}}
    if route:
        placed = (route/"placement.json").is_file()
        manifest = route/("placement.json" if placed else "results.json")
        hashes = json.loads(manifest.read_text())["sha256"]
        required = ["cells.lef", "graph.json"]
        if not placed:
            required.extend(["routed.spef", "routed.def", "rc.json"])
        required.extend(["openroad.log", "placed.def"])
        for name in required:
            if hashes[name] != digest(route/name):
                raise ValueError(f"changed file {route/name}")
        log = (route/"openroad.log").read_text()
        marker = "PLACEMENT checked=1" if placed else "ROUTE routed=1 drc=0"
        if marker not in log or "[ERROR" in log:
            raise ValueError(f"incomplete build at {route}")
        results["sha256"] = {name: hashes[name] for name in required}
        if placed:
            return results
        rc = json.loads((route/"rc.json").read_text())
        if rc.keys() != {wire for wire in nets if len(nets[wire]) > 1}:
            raise ValueError(f"RC coverage differs from {route/'graph.json'}")
        results["cap_ff"] = {label: stats([rc[n]["cap_ff"] for n in wires])
                             for label, wires in sorted(groups.items())}
    return results


def compare(source, trial=None, localize=False, pair_taps=False, shorten=False):
    if pair_taps and not localize:
        raise ValueError("pairing branches requires local placement")
    if shorten and not localize:
        raise ValueError("shortening rails requires local placement")
    original = Placement(source)
    new = deepcopy(original)
    if localize:
        optimize(new, pair_taps=pair_taps, shorten=shorten)
    Rows(new)
    apply(new, assignment(new))
    if trial:
        final = Placement(trial)
        for key in ("instances", "ports", "fixed", "rows", "lef"):
            if getattr(final, key) != getattr(new, key):
                raise ValueError(f"wrong {key} in {trial}")
        for key in ("cells", "nets", "ports", "branches", "widths", "cell_area_um2"):
            if final.graph[key] != new.graph[key]:
                raise ValueError(f"wrong {key} in {trial/'graph.json'}")
        if final.graph["source_placement_sha256"] != digest(source/"placed.def"):
            raise ValueError("wrong seed placement")
        if (final.graph["localize"] != localize or final.graph.get("pair_taps", False) != pair_taps
                or final.graph.get("shorten", False) != shorten):
            raise ValueError("wrong placement mode")
    branches = original.graph["branches"]
    return dict(source=source.name, trial=trial.name if trial else None, localize=localize,
                pair_taps=pair_taps,
                **({"shorten": True} if shorten else {}),
                area_um2=original.graph["cell_area_um2"],
                moved_cells=sum(pos != new.instances[k] for k, pos in original.instances.items()),
                changed_leaf=sum(pair != new.graph["branches"][k] for k, pair in branches.items()),
                before=metrics(original, source if trial else None), after=metrics(new, trial))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("trial", nargs="?", type=Path, help="matched placement or routed wires build")
    parser.add_argument("--localize", action="store_true")
    parser.add_argument("--pair-taps", action="store_true")
    parser.add_argument("--shorten", action="store_true")
    args = parser.parse_args()
    result = compare(args.source, args.trial, args.localize, args.pair_taps, args.shorten)
    print(json.dumps(result, indent=2, allow_nan=False))
