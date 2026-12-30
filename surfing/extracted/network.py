"""Map the OpenRCX SPEF onto the individual SPICE signal pins."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isfinite
import re

from surfing.wires import build, report


def verify_route(path, deck):
    graph = json.loads((path / "graph.json").read_text())
    summary = json.loads((path / "results.json").read_text())
    for name in ("routed.spef", "graph.json", "cells.lef", "rc.json", "sink_r.json"):
        if report.digest(path / name) != summary["sha256"][name]:
            raise ValueError(f"stale route file {name}")
    netlist = build.connectivity(deck, interfaces=graph.get("interfaces"))
    for key in ("ports", "cells", "nets", "branches"):
        if netlist[key] != graph[key]:
            raise ValueError(f"SPICE and route disagree on {key}")
    spef = (path / "routed.spef").read_text()
    rc, sinks = report.extract(spef, graph["nets"])
    if rc != json.loads((path / "rc.json").read_text()) or sinks != json.loads(
            (path / "sink_r.json").read_text()):
        raise ValueError("wire loads or sink paths differ from SPEF")
    return graph, spef


def parse(spef, nets):
    """Read a verified OpenRCX SPEF. Keep each physical coupling capacitor once."""
    head, *sections = spef.split("\n*D_NET ")
    names = dict(re.findall(r"^(\*\d+) (\w+)$", head, re.M))

    def resolve(token):
        prefix, sep, suffix = token.partition(":")
        return names.get(prefix, prefix) + sep + suffix

    resistors, ground = [], defaultdict(float)
    owners, entries = {}, defaultdict(Counter)
    for section in sections:
        start, *rows = section.strip().splitlines()
        net = resolve(start.split()[0])
        mode = None
        for row in rows:
            fields = row.split()
            if not fields:
                continue
            if fields[0].startswith("*") and fields[0] not in ("*I", "*P"):
                mode = fields[0]
                continue
            if mode == "*CONN":
                pin = resolve(fields[1])
                direction = "O" if nets[net][pin] == "output" else "I"
                if pin == net:
                    direction = "I" if direction == "O" else "O"
                if fields[2] != direction:
                    raise ValueError(f"wrong pin direction at {pin}")
                continue
            value = float(fields[-1])
            if not isfinite(value) or value < 0:
                raise ValueError(f"invalid element {row}")
            pins = tuple(map(resolve, fields[1:-1]))
            if mode == "*RES":
                a, b = pins
                if value == 0 or a == b:
                    raise ValueError(f"degenerate resistor {row}")
                resistors.append((a, b, value))
                for pin in pins:
                    if owners.setdefault(pin, net) != net:
                        raise ValueError(f"shared resistor node {pin}")
            elif mode == "*CAP" and len(pins) == 1:
                ground[net, pins[0]] += value * 1000
            elif mode == "*CAP" and len(pins) == 2:
                a, b = sorted(pins)
                entries[a, b, value*1000][net] += 1
            else:
                raise ValueError(f"unsupported record {row}")
    caps = []
    for (net, pin), value in ground.items():
        if owners.get(pin) != net:
            raise ValueError(f"ground cap disconnected at {pin}")
        if value:
            caps.append((pin, "0", value))
    for (a, b, value), counts in entries.items():
        if (a not in owners or b not in owners or owners[a] == owners[b] or
                counts != Counter([owners[a], owners[b]])):
            raise ValueError(f"coupling records disagree at {a} and {b}")
        if value:
            caps.append((a, b, value))
    return resistors, caps


def pin_names(graph):
    """Preserve driver, external port and fast pin names used by tile.measure."""
    aliases = {pin: node for node, (_, pin) in graph["branches"].items()}
    names = {}
    for net, pins in graph["nets"].items():
        for pin, role in pins.items():
            if pin in aliases:
                names[pin] = aliases[pin]
            elif pin == net or (role == "output" and net not in graph["ports"]):
                names[pin] = net
            else:
                names[pin] = "pin_" + pin.replace(":", "_")
    if len(set(names.values())) != len(names):
        raise ValueError("pin aliases short distinct terminals")
    return names


def parallel_drivers(graph):
    """Each wide timing abstract represents parallel copies on one set of pins."""
    original = dict(cells=graph["cells"], nets=graph["nets"], widths=graph["widths"].copy())
    drive = {k:graph[k] for k in ("tx_drive", "data_drive") if k in graph}
    build.widen(original, graph["boost"], **drive)
    if graph["physical_kinds"] != original["physical_kinds"]:
        raise ValueError("wide cell abstracts disagree with the drive plan")
    return graph["boost"]


def wires(graph, spef, names, coupled=False):
    resistors, caps = parse(spef, graph["nets"])
    internal = {}

    def node(pin):
        if pin in names:
            return names[pin]
        if not re.fullmatch(r"\w+:\d+", pin):
            raise ValueError(f"unexpected SPEF node {pin}")
        return internal.setdefault(pin, "rc" + str(len(internal)))

    lines = [f"Rrc{i} {node(a)} {node(b)} {r:.12g}"
             for i, (a, b, r) in enumerate(resistors)]
    ground, pairs = defaultdict(float), []
    for a, b, ff in caps:
        if b == "0":
            ground[node(a)] += ff
        elif coupled:
            pairs.append((node(a), node(b), ff))
        else:
            ground[node(a)] += ff
            ground[node(b)] += ff
    pairs.extend((a, "0", ff) for a, ff in ground.items())
    lines.extend(f"Crc{i} {a} {b} {ff:.12g}f" for i, (a, b, ff) in enumerate(pairs))
    stats = dict(resistors=len(resistors), ground_caps=len(ground),
                 coupling_caps=len(pairs)-len(ground), internal_nodes=len(internal),
                 ground_ff=round(sum(ground.values()), 6),
                 coupling_ff=round(sum(c for _, b, c in pairs if b != "0"), 6))
    return lines, stats


def annotate(design, path, coupled=False):
    """Replace estimated wires, preserving intentional padding and external Q loads."""
    graph, spef = verify_route(path, design["deck"])
    if design.get("interfaces", {}) != graph.get("interfaces", {}):
        raise ValueError("SPICE and route disagree on master interfaces")
    orders = build.pin_order(graph.get("interfaces"))
    names = pin_names(graph)
    network, stats = wires(graph, spef, names, coupled)
    lines = []
    used = set()
    for index, line in enumerate(design["deck"].splitlines()):
        if line.startswith("X"):
            parts = line.split()
            cell = parts[0].lower()
            kind = graph["cells"][cell][0]
            pins = orders["inv" if kind == "tree_inv" else kind].split()
            for j, pin in enumerate(pins, 1):
                key = f"{cell}:{pin}"
                parts[j] = names[key]
                used.add(key)
            line = " ".join(parts)
        elif line.startswith("Cpad"):
            inst, _, ref, value = line.split()
            pin = inst.lower() + ":a"
            used.add(pin)
            line = f"{inst} {names[pin]} {ref} {value}"
        elif re.match(r"Cwire|Cb\d+_|Rp\d+_", line):
            continue
        elif index and re.match(r"[RC]", line) and not line.startswith("Cq"):
            raise ValueError(f"unaccounted passive device {line}")
        elif line == ".control":
            lines.extend(network)
            extra = sorted({value for value in names.values()
                            if value.startswith(("pin_xg", "pin_xrx", "pin_xtx"))})
            for i in range(0, len(extra), 24):
                lines.append(".save " + " ".join(f"v({n})" for n in extra[i:i+24]))
        lines.append(line)
    if used != names.keys() - graph["ports"].keys():
        raise ValueError("incomplete cell annotation")
    stats.update(connected_pins=len(used), external_ports=len(graph["ports"]),
                 route=path.name, coupled=coupled, spef_sha256=report.digest(path/"routed.spef"),
                 graph_sha256=report.digest(path/"graph.json"),
                 ideal_deck_sha256=sha256(design["deck"].encode()).hexdigest())
    if "boost" in graph:
        stats["routed_boost"] = parallel_drivers(graph)
    if "tx_drive" in graph:
        stats["routed_tx"] = graph["tx_drive"]
    if "data_drive" in graph:
        stats["routed_data"] = graph["data_drive"]
    if "stretch_taps" in graph:
        stats["routed_stretch_taps"] = graph["stretch_taps"]
    return dict(design, deck="\n".join(lines)+"\n", annotation=stats)
