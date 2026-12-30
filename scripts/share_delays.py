#!/usr/bin/env python3
"""Share delay chains where several loads use the same driver and cell sequence."""

import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path

from trial import apply_edits, digest, loads, read


def sequences(plan):
    chains = defaultdict(list)
    for edit in plan["edits"]:
        if "resize" not in edit:
            for pin in loads(edit):
                chains[pin].extend([edit["cell"]] * edit["count"])
    return chains


def segments(paths, depth=0):
    """Emit the common prefix first, then each group that needs a longer chain."""
    groups = defaultdict(list)
    for pin, cells in paths:
        if len(cells) > depth:
            groups[cells[depth]].append((pin, cells))
    for cell, group in groups.items():
        end = depth + 1
        while all(len(cells) > end and cells[end] == cell for _, cells in group):
            end += 1
        pins = [pin for pin, _ in group]
        edit = dict(sink=pins[0], cell=cell, count=end - depth)
        if len(pins) > 1:
            edit["also"] = pins[1:]
        yield edit
        yield from segments(group, end)


def share(plan, netlist, mapped_sha256, max_loads=None):
    """Keep the original ordered delays on every load, changing only fanout."""
    if max_loads is not None and max_loads < 1:
        raise ValueError("max_loads must be positive")
    top = plan["top"]
    apply_edits(deepcopy(netlist), plan, top, mapped_sha256)
    cells = netlist["modules"][top]["cells"]
    drivers = defaultdict(list)
    chains = sequences(plan)
    for pin, path in chains.items():
        name, port = pin.rsplit("/", 1)
        bit, = cells[name]["connections"][port]
        drivers[bit].append((pin, path))
    edits = [e for e in plan["edits"] if "resize" in e]
    for paths in drivers.values():
        # With a group limit, cluster similar delays so long paths can share.
        paths.sort(key=lambda pair: pair[1], reverse=True)
        step = max_loads or len(paths)
        for start in range(0, len(paths), step):
            edits.extend(segments(paths[start:start + step]))
    result = dict(plan, edits=edits)
    apply_edits(deepcopy(netlist), result, top, mapped_sha256)
    if sequences(result) != chains:
        raise ValueError("sharing changed a load's delay sequence")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True, help="unmodified trial root")
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--max-loads", type=int, help="maximum original loads per group")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        plan = read(args.plan)
        base = args.build / plan["top"]
        netlist = read(base / "mapped.json")
        signature = digest(base / "mapped.v")
        hashes = read(args.build / "route" / plan["top"] / "trial.json")["sha256"]
        if signature != hashes["mapped.v"] or digest(base / "mapped.json") != hashes["mapped.json"]:
            raise ValueError("mapping changed since the original route")
        result = share(plan, netlist, signature, args.max_loads)
        with args.out.open("x") as out:
            json.dump(result, out, indent=2)
            out.write("\n")
        before, after = (sum(e.get("count", 0) for e in p["edits"]) for p in (plan, result))
        print(f"Delay cells {before} -> {after}. Route and time the changed loads.")
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
