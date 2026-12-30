"""Select data drive strength from a verified routed wire load."""
from collections import Counter
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
LIB = "drive/strong.spice"
OPS = ("sbuf", "sxor", "sand", "smaj")
PIN_FF = 2.5


def strength(ff):
    if not isfinite(ff) or ff < 0:
        raise ValueError("invalid total capacitive load")
    if ff < 17:
        return 1
    if ff <= 30:
        return 2
    return 3 if ff <= 45 else 4


def assignments(graph, rc):
    """Use the placed master on a refitted route, otherwise size by load."""
    result = {}
    for name, (op, pins) in graph["cells"].items():
        if op not in OPS:
            continue
        loads = []
        for pin in ("yt", "yf"):
            net = pins[pin]
            connections = graph["nets"][net]
            if (connections.get(name + ":" + pin) != "output"
                    or list(connections.values()).count("input") != len(connections)-1):
                raise ValueError(f"wrong net for {name}:{pin}")
            ff = rc[net]["cap_ff"]
            if ff < 0:
                raise ValueError(f"negative wire capacitance at {net}")
            loads.append(ff + PIN_FF * (len(connections)-1))
        result[name] = op, max(map(strength, loads)), max(loads)
    if "data_drive" in graph:
        # A refit changes the wire loads. Repeating threshold selection here
        # would replace physical instances without moving their pin locations.
        placed = graph["data_drive"]
        if (not isinstance(placed, dict) or not placed.keys() <= result.keys()
                or any(type(k) is not int or k not in (2, 3, 4) for k in placed.values())):
            raise ValueError("invalid routed data strengths")
        for name, (op, _, load) in result.items():
            tier = placed.get(name, 1)
            expected = op if tier == 1 else f"{op}_x{tier}"
            if graph["physical_kinds"].get(name) != expected:
                raise ValueError(f"data master disagrees with strength for {name}")
            result[name] = op, tier, load
    return result


def resize(d, route, *, extracted=False):
    """Retain the routed wires. The optional extraction covers the changed cells."""
    route = Path(route)
    summary = json.loads((route / "results.json").read_text())
    graph = (route / "graph.json").read_bytes()
    rc = (route / "rc.json").read_bytes()
    if (sha256(graph).hexdigest() != d["annotation"]["graph_sha256"] or
            sha256(graph).hexdigest() != summary["sha256"]["graph.json"] or
            d["annotation"]["spef_sha256"] != summary["sha256"]["routed.spef"] or
            sha256(rc).hexdigest() != summary["sha256"]["rc.json"]):
        raise ValueError("route changed after annotation")
    files = d.get("cell_files", {})
    if LIB in d["libs"] or {"sized.spice", "raised_sized.spice"} & files.keys():
        raise ValueError("data drive already changed")
    if "rails.spice" in files:
        extracted = True
        source = "rails.spice"
    elif "cells/dual.spice" in d["libs"]:
        source = "dual.spice"
    else:
        raise ValueError("missing dual-rail library")
    graph = json.loads(graph)
    placed = graph.get("data_drive")
    if "routed_data" in d["annotation"] and d["annotation"]["routed_data"] != placed:
        raise ValueError("data strengths differ from wire annotation")
    if placed is not None and graph.get("data_sha256") != sha256((HERE / "raised.lef").read_bytes()).hexdigest():
        raise ValueError("resized data abstract differs from the route")
    library = "sized.spice" if extracted else "strong.spice"
    if placed is not None and extracted:
        library = "raised_sized.spice"
    path = HERE / ("raised.spice" if library == "raised_sized.spice" else library)
    plan = assignments(graph, json.loads(rc))
    # The three-input parity matrix has no drive variants. Still verify
    # that each instance in the routed graph appears exactly once.
    for cell, (kind, _) in graph["cells"].items():
        if kind == "sxor3":
            plan[cell] = kind, 1, None
    lines = []
    counts = Counter()
    inserted = 0
    for line in d["deck"].splitlines():
        if line == f'.include "{source}"':
            lines.append(line)
            line = f'.include "{library}"'
            inserted += 1
        elif re.match(r"^Xg[0-9]+\s", line, re.I):
            cell = line.split()[0].lower()
            if cell not in plan:
                raise ValueError(f"unknown or duplicate gate {cell}")
            op, tier, _ = plan.pop(cell)
            if line.split()[-1] != op:
                raise ValueError(f"unexpected logic cell {line}")
            counts[op + "_x" + str(tier)] += 1
            if tier > 1:
                target = f"{op}_x{tier}" if extracted else f"drive_{op} strength={tier}"
                line = line.rsplit(None, 1)[0] + " " + target
        lines.append(line)
    if plan or inserted != 1:
        raise ValueError("incomplete data drive assignment")
    annotation = dict(d["annotation"], drive_counts=dict(sorted(counts.items())),
                      drive_sha256=sha256(path.read_bytes()).hexdigest(),
                      drive_pin_estimate_ff=PIN_FF)
    if placed is not None:
        annotation["routed_data"] = placed
    result = dict(d, deck="\n".join(lines)+"\n", annotation=annotation)
    if extracted:
        from surfing.layout.deck import shared
        result["cell_files"] = {**files, library: shared(path.read_text())}
        annotation["drive_cells"] = "extracted"
    else:
        result["libs"] = [*d["libs"], LIB]
    return result
