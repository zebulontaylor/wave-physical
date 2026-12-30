"""Project a registered SKY130 route into a parent block. All geometry is in nm."""

from collections import defaultdict
import json
import re

from surfing.assembly import geometry
from surfing.compile import emit
from surfing.compile_io import interface
from surfing.compile_route import execute
from surfing.registered_route.audit import supplies
from surfing.wires.report import digest, extract


POWER = dict(VDD="POWER", VSS="GROUND")


def verified(route, lower, tech):
    """Bind the lowered graph, receiver order, connected devices, SPEF and routed metal."""
    execute.verify(route)
    manifest = json.loads((route / "inputs.json").read_text())
    graph = json.loads((route / "graph.json").read_text())
    if manifest["sky130hd.tlef"] != digest(tech) or graph["lower_sha256"] != digest(lower):
        raise ValueError("technology or lowered graph differs from route")
    source = json.loads(lower.read_text())
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", source["name"]):
        raise ValueError("expected a simple module identifier")
    profile = graph["profile"]
    d = emit.design(source, emit.vectors(route / "training.hex"),
                    folded=profile != "tight", weak=profile == "weak")
    rebuilt = interface.attach(d, interface.core(d))
    for key, value in rebuilt["graph"].items():
        # The router loads the whole logic library. The compiler only resolves
        # widths for instantiated masters, leaving unused defaults in this table.
        if key == "widths":
            if any(value[m] != graph[key][m] for m in graph["counts"]):
                raise ValueError("different instantiated master width")
        elif value != graph.get(key):
            raise ValueError(f"inconsistent registered graph field {key}")
    if "\n".join(rebuilt["devices"].values()) + "\n" != (route / "source.spice").read_text():
        raise ValueError("inconsistent device list")
    rc, sinks = extract((route / "routed.spef").read_text(), graph["nets"])
    if (rc != json.loads((route / "rc.json").read_text())
            or sinks != json.loads((route / "sink_r.json").read_text())):
        raise ValueError("captured loads differ from SPEF")
    return source, graph, rc


def intersection(box, other):
    x, y = max(box[0], other[0]), max(box[1], other[1])
    r, t = min(box[2], other[2]), min(box[3], other[3])
    if x < r and y < t:
        return x, y, r, t


def subtract(box, hole):
    """Cut one rectangle from a blockage without creating overlapping fragments."""
    overlap = intersection(box, hole)
    if not overlap:
        return [tuple(box)]
    x, y, r, t = box
    a, b, c, d = overlap
    pieces = [(x, y, a, t), (c, y, r, t), (a, y, c, b), (a, d, c, t)]
    return [p for p in pieces if p[0] < p[2] and p[1] < p[3]]


def edges(text, die, ports, nets, widths):
    """Require every signal to face out on a preferred track and touch its own route."""
    w, h = die
    positions, grids = {}, {}
    for name, (layer, x, y, r, t) in ports.items():
        sides = [s for s, distance in zip("WSEN", (x, y, w - r, h - t)) if distance == 0]
        if len(sides) != 1 or not (0 <= x < r <= w and 0 <= y < t <= h):
            raise ValueError(f"{name} must touch one edge")
        side, = sides
        axis, depth, centre, width = {
            "S": ("X", t, x + r, r - x), "N": ("X", h - y, x + r, r - x),
            "W": ("Y", r, y + t, t - y), "E": ("Y", w - x, y + t, t - y),
        }[side]
        if (layer, axis) not in (("met2", "X"), ("met3", "Y")) or width != widths[layer]:
            raise ValueError(f"{name} not on a preferred layer")
        grid, = re.findall(rf"^TRACKS {axis} (\d+) DO (\d+) STEP (\d+) LAYER {layer} ;$", text, re.M)
        start, n, step = map(int, grid)
        track, rem = divmod(centre - 2 * start, 2 * step)
        if rem or not 0 <= track < n:
            raise ValueError(f"{name} off track")
        grids[axis] = step
        if not any(l == layer and intersection((x, y, r, t), b) for l, *b in nets[name][1]):
            raise ValueError(f"{name} does not land on its wire")
        positions[name] = dict(edge=side, depth_nm=depth, layer=layer, rect_nm=[x, y, r, t])
    return positions, grids


def supply_access(width, power, nets, spacing):
    """Reserve only straight met5 approaches with clearance to other nets."""
    metal = [(net, box) for net, (_, shapes) in nets.items() for layer, *box in shapes
             if layer == "met5"]
    approaches = {name: [] for name in power}
    for name, stripes in power.items():
        for layer, x, y, r, t in stripes:
            if layer != "met5":
                continue
            for a, b in ((0, x), (r, width)):
                guard = (a - spacing, y - spacing, b + spacing, t + spacing)
                if a < b and not any(net != name and intersection(guard, box) for net, box in metal):
                    approaches[name].append((a, y, b, t))
    return approaches


def blockages(die, layers, ports, power, nets, access):
    """Leave each pin band open except for other routed conductors in that band."""
    w, h = die
    obs = {}
    for layer in layers:
        inset = defaultdict(int)
        for p in ports.values():
            if p["layer"] == layer:
                inset[p["edge"]] = max(inset[p["edge"]], p["depth_nm"])
        inner = (inset["W"], inset["S"], w - inset["E"], h - inset["N"])
        boxes = [inner]
        # Upper-level power contacts use the metal already present in the DEF.
        for stripes in power.values():
            for lay, *stripe in stripes:
                if layer == lay:
                    boxes = [rect for box in boxes for rect in subtract(box, stripe)]
        if layer == "met5":
            for runs in access.values():
                for gap in runs:
                    boxes = [rect for box in boxes for rect in subtract(box, gap)]
        if inset:
            for name, (_, shapes) in nets.items():
                for lay, *box in shapes:
                    if lay != layer:
                        continue
                    for piece in subtract(box, inner):
                        p = ports.get(name)
                        boxes.extend(subtract(piece, p["rect_nm"]) if p and p["layer"] == lay else [piece])
        obs[layer] = sorted(set(boxes))
        for p in ports.values():
            if p["layer"] == layer and any(intersection(p["rect_nm"], b) for b in boxes):
                raise ValueError("signal pin overlaps another conductor")
    return obs


def geometry_view(route, tech, graph):
    text = (route / "routed.def").read_text()
    tlef = tech.read_text()
    widths, _ = geometry.technology(tlef)
    wires = []
    parts, ports, nets, _ = geometry.parse(text, tlef, wires)
    die = tuple(map(int, re.search(r"^DIEAREA \( 0 0 \) \( (\d+) (\d+) \) ;$", text, re.M).groups()))
    if {k: v[0] for k, v in parts.items()} != graph["physical_kinds"]:
        raise ValueError("different DEF cells")
    directions = {name: re.search(r"DIRECTION (\w+)", body)[1].lower()
                  for name, body in geometry.sections(text, "PINS")}
    if graph["ports"] != directions or nets.keys() != graph["nets"].keys() | POWER.keys():
        raise ValueError("different DEF interface")
    for name, pins in graph["nets"].items():
        actual = [pin if inst == "PIN" else f"{inst}:{pin}" for inst, pin in nets[name][0]]
        if sorted(pins) != sorted(actual):
            raise ValueError(f"DEF terminal mismatch on {name}")
    positions, grids = edges(text, die, ports, nets, widths)
    # No macro cell may extend into an unblocked signal-pin band.
    cells_lef = (route / "cells.lef").read_text()
    sizes, _ = geometry.masters(cells_lef)
    gap = min(min(x, y, die[0] - x - sizes[m][0], die[1] - y - sizes[m][1])
              for m, x, y, _ in parts.values())
    if gap < max(p["depth_nm"] for p in positions.values()):
        raise ValueError("cell inside the signal access band")
    rails = supplies(text)
    power = {}
    for name in POWER:
        stripes = [(l, *b) for net, l, *b in wires if net == name and l in ("met4", "met5")]
        if {s[0] for s in stripes} != {"met4", "met5"}:
            raise ValueError(f"incomplete supply mesh for {name}")
        cuts = [tuple(b) for layer, *b in nets[name][1] if layer == "via4"]
        for vertical in (b[1:] for b in stripes if b[0] == "met4"):
            for horizontal in (b[1:] for b in stripes if b[0] == "met5"):
                cross = intersection(vertical, horizontal)
                if not cross or not any(intersection(cross, cut) == cut for cut in cuts):
                    raise ValueError(f"missing via4 crossing on {name}")
        power[name] = sorted(stripes)
        rails[name]["edge_contacts"] = sum(x == 0 or y == 0 or r == die[0] or t == die[1]
                                            for _, x, y, r, t in stripes)
    if re.search(r"\bLAYER\s+met5\b", cells_lef):
        raise ValueError("cell met5 could obstruct power access")
    layer = tlef.split("\nLAYER met5\n")[1].split("END met5")[0]
    spacing = geometry.nm(re.search(r"WIDTH 0 (\S+) ;", layer)[1])
    access = supply_access(die[0], power, nets, spacing)
    obs = blockages(die, widths, positions, power, nets, access)
    return dict(die_nm=die, origin_grid_nm=grids, ports=positions, supplies=rails,
                stripes_nm=power, reserved_met5_nm=access, obs_nm=obs)
