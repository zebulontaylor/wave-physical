"""Select a stronger XOR3 when either routed rail exceeds the load limit."""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path


LIMIT_FF = 20


def loads(deck):
    """Sum explicit ground and coupling capacitance at both rails of each XOR3."""
    network, capacitance = defaultdict(set), defaultdict(float)
    pairs = {}
    for line in deck.splitlines():
        if line.startswith("Rrc"):
            _, a, b, _ = line.split()
            network[a].add(b)
            network[b].add(a)
        elif line.startswith("Crc"):
            _, a, b, value = line.split()
            if not value.endswith("f"):
                raise ValueError("Expected wire capacitance in fF")
            amount = float(value[:-1])
            if not isfinite(amount) or amount < 0:
                raise ValueError("Invalid wire capacitance")
            capacitance[a] += amount
            capacitance[b] += amount
        elif line.startswith("X") and line.endswith(" sxor3"):
            name, *args, t, n, supply, _ = line.split()
            if len(args) != 7 or name in pairs or supply != "vdd":
                raise ValueError(line)
            pairs[name] = t, n

    def load(pin):
        todo = {pin}
        seen = set()
        while todo:
            node = todo.pop()
            seen.add(node)
            todo.update(network[node] - seen)
        total = sum(capacitance[p] for p in sorted(seen))
        if total <= 0:
            raise ValueError(f"No wire capacitance found for {pin}")
        return round(total, 6)

    return {name: [load(t), load(n)] for name, (t, n) in pairs.items()}


def plan(pairs):
    for name, pair in pairs.items():
        if len(pair) != 2 or any(not isfinite(x) or x <= 0 for x in pair):
            raise ValueError(f"Expected two positive wire capacitances for {name}")
    selected = {k: pair for k, pair in pairs.items() if max(pair) > LIMIT_FF}
    return dict(
        limit_ff=LIMIT_FF, pairs=len(pairs), selected_ff=selected,
        largest_unchanged_ff=max((max(p) for k, p in pairs.items() if k not in selected), default=0),
    )


def select(deck):
    summary = plan(loads(deck))
    lines = []
    for line in deck.splitlines(keepends=True):
        if line.startswith("X") and line.split()[0] in summary["selected_ff"]:
            line = line.removesuffix("\n") + "_drive" + ("\n" if line.endswith("\n") else "")
        lines.append(line)
    return "".join(lines), summary


def route_plan(folder):
    """Give the compiler a proposed master map for its next placement."""
    hashes = json.loads((folder / "results.json").read_bytes())["sha256"]
    inputs = {}
    for name in ("graph.json", "rc.json"):
        data = (folder / name).read_bytes()
        if sha256(data).hexdigest() != hashes[name]:
            raise ValueError(f"Stale route input {name}")
        inputs[name] = json.loads(data)
    rc = inputs["rc.json"]
    pairs = {}
    for name, (master, pins) in inputs["graph.json"]["cells"].items():
        if master == "sxor3":
            rows = [rc[pins[pin]] for pin in ("yt", "yf")]
            pairs[name] = [round(r["ground_ff"] + r["coupling_ff"], 6) for r in rows]
    result = plan(pairs)
    result["masters"] = {name: "sxor3_drive" for name in result["selected_ff"]}
    result["sha256"] = {name: hashes[name] for name in inputs}
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(route_plan(parser.parse_args().folder), indent=2))
