#!/usr/bin/env python3
"""Shorten large data-rail detours using unused global routing capacity."""

import argparse
from collections import Counter
import heapq
import json
from pathlib import Path
import re
import sys

# The route worker copies this script into build/surfing/compact_route/TRIAL.
ROOT = Path(__file__).resolve()
sys.path.insert(0, str(ROOT.parents[4] if ROOT.parent.parent.parent.name == "surfing" else ROOT.parents[2]))
from surfing.grouping.group import Placement, _geometry, hpwl
from surfing.wires.report import digest


LAYERS = ("li1", "met1", "met2", "met3", "met4", "met5")


class CorePins(Placement):
    """Use the placed data pins without interpreting HD cells' li1 access shapes."""

    def __init__(self, folder, graph):
        self.graph = graph
        self.ports = {}
        self.instances = {}
        lef = (folder/"cells.lef").read_text()
        placement = (folder/"placed.def").read_text()
        masters = graph["physical_kinds"]
        if ("UNITS DISTANCE MICRONS 1000 ;" not in placement or
                masters.keys() != graph["cells"].keys()):
            raise ValueError("invalid mixed placement")
        pattern = r" - (\w+) (\w+) \+ (?:PLACED|FIXED) \( (\d+) (\d+) \) (N|FS|S|FN) ;"
        for key, master, x, y, orient in re.findall(pattern, placement):
            if key in self.instances or master != masters.get(key):
                raise ValueError(f"unexpected mixed-height instance {key}")
            self.instances[key] = int(x), int(y), orient
        if self.instances.keys() != masters.keys():
            raise ValueError("incomplete mixed placement")
        # The registered wrapper appends HD macros after the unchanged core.
        self.lef = _geometry(lef.split("MACRO sky130_fd_sc_hd__", 1)[0])
        for key, pins in graph["nets"].items():
            if re.fullmatch("[nt][0-9]+", key):
                for terminal in pins:
                    name, port = terminal.split(":")
                    if masters[name] not in self.lef or port not in self.lef[masters[name]][2]:
                        raise ValueError(f"non-core data terminal {terminal}")


def placement(folder):
    graph = json.loads((folder/"graph.json").read_text())
    if graph.get("design") in ("dot4_reg", "tile_reg"):
        return CorePins(folder, graph)
    return Placement(folder)


def parse(text):
    nets = {}
    for block in text.removesuffix(")\n").split(")\n"):
        name, paren, *rows = block.splitlines()
        if name in nets or paren != "(" or not rows or not re.fullmatch(r"\w+", name):
            raise ValueError(f"bad guide section {name}")
        boxes = []
        for row in rows:
            a, b, c, d, layer = row.split()
            if layer not in LAYERS:
                raise ValueError(f"unexpected layer {layer}")
            boxes.append((*map(int, (a, b, c, d)), LAYERS.index(layer)))
        nets[name] = boxes
    return nets


def serialize(nets):
    blocks = []
    for name, boxes in nets.items():
        blocks.extend([name, "("])
        blocks.extend(f"{a} {b} {c} {d} {LAYERS[z]}" for a, b, c, d, z in boxes)
        blocks.append(")")
    return "\n".join(blocks) + "\n"


def capacity(text):
    """Return remaining preferred-direction tracks per positive grid edge."""
    xs, ys, *rows = text.splitlines()
    xs, ys = [list(map(int, line.split())) for line in (xs, ys)]
    pitch = xs[1]
    if pitch <= 0 or any(axis != list(range(0, pitch*len(axis), pitch)) for axis in (xs, ys)):
        raise ValueError("expected a square grid starting at the die origin")
    free = {}
    for row in rows:
        x, y, z, cap, used = map(float, row.split())
        if (not all(i.is_integer() for i in (x, y, z, cap, used)) or
                not (0 <= x < len(xs) and 0 <= y < len(ys) and 2 <= z <= 5)
                or min(cap, used) < 0 or (x, y, z) in free):
            raise ValueError(f"bad grid entry {row}")
        free[int(x), int(y), int(z)] = int(cap-used)
    if len(free) != len(xs)*len(ys)*4:
        raise ValueError("incomplete capacity grid")
    return pitch, free


def die_size(folder):
    match = re.search(r"^DIEAREA \( 0 0 \) \( (\d+) (\d+) \) ;$",
                      (folder/"placed.def").read_text(), re.M)
    if not match:
        raise ValueError("expected die at grid origin")
    return tuple(map(int, match.groups()))


def expand(boxes, pitch, die=None):
    """Convert guide strips to grid vertices and planar edges."""
    vertices, edges = set(), set()
    for a, b, c, d, z in boxes:
        if die:
            # FastRoute includes the sub-pitch remainder in its last tile.
            # It contributes no additional planar edge.
            if c > die[0] or d > die[1]:
                raise ValueError("guide exceeds die")
            if c == die[0]:
                c -= c % pitch
            if d == die[1]:
                d -= d % pitch
        if any(v % pitch for v in (a, b, c, d)) or a >= c or b >= d:
            raise ValueError("expected interior guide on grid")
        if (d-b if z % 2 else c-a) != pitch:
            raise ValueError("wrong-way guide")
        for x in range(a//pitch, c//pitch):
            for y in range(b//pitch, d//pitch):
                vertices.add((x, y, z))
                if (x+1)*pitch < c or (y+1)*pitch < d:
                    edges.add((x, y, z))
    return vertices, edges


def strips(vertices, edges, pitch):
    """Emit maximal preferred-direction runs, including isolated via landings."""
    boxes = []
    for x, y, z in sorted(vertices):
        dx, dy = z%2, 1-z%2
        if (x-dx, y-dy, z) in edges:
            continue
        u, v = x, y
        while (u, v, z) in edges:
            u, v = u+dx, v+dy
        boxes.append((x*pitch, y*pitch, (u+1)*pitch, (v+1)*pitch, z))
    if expand(boxes, pitch) != (vertices, edges):
        raise ValueError("guide serialization changed the path")
    return boxes


def shortest(pins, free, old):
    """Find routes from each occupied pin cell through available tracks."""
    xs, ys, _ = zip(*pins)
    x0, x1 = min(xs)-2, max(xs)+2
    y0, y1 = min(ys)-2, max(ys)+2

    def neighbors(p):
        x, y, z = p
        for sign in (-1, 1):
            if 2 <= z+sign <= 5:
                yield (x, y, z+sign), 5
            q = x+sign*(z%2), y+sign*(1-z%2), z
            edge = min(p, q)
            if x0 <= q[0] <= x1 and y0 <= q[1] <= y1 and q in free:
                remaining = free[edge] + int(edge in old)
                if remaining > 0:
                    # Prefer spare tracks and keep long trunks above dense met2 pins.
                    yield q, 10 + (4 if z == 2 else 0) + 8//remaining

    def paths(pin):
        q = [(0, pin)]
        dist = {pin: 0}
        parent = {}
        while q:
            cost, p = heapq.heappop(q)
            if cost != dist[p]:
                continue
            for nxt, step in neighbors(p):
                if cost + step < dist.get(nxt, float("inf")):
                    dist[nxt] = cost + step
                    parent[nxt] = p
                    heapq.heappush(q, (cost+step, nxt))
        return dist, parent

    return {p: paths(p) for p in sorted(pins)}


def tree(pins, free, old):
    """Meet two or three shortest-path trees at the cheapest common vertex."""
    paths_by_pin = shortest(pins, free, old).values()
    common = set.intersection(*(set(d) for d, _ in paths_by_pin))
    if not common:
        return None
    meet = min(common, key=lambda p: (sum(d[p] for d, _ in paths_by_pin), p))
    vertices, edges = {meet}, set()
    for _, parent in paths_by_pin:
        p = meet
        while p in parent:
            q = parent[p]
            vertices.add(q)
            if p[2] == q[2]:
                edges.add(min(p, q))
            p = q
    return vertices, edges


def leaf_trees(pins, driver, free, old):
    """Grow a tree from the driver, trying each sink as its first branch."""
    routes = shortest(pins, free, old)
    if any(driver not in dist for dist, _ in routes.values()):
        return
    seen = set()
    for first in sorted(pins-{driver}):
        points, edges = {driver}, set()
        while pins - points:
            choices = {first} if points == {driver} else pins - points
            _, pin, start = min((routes[k][0][v], k, v) for k in choices for v in points)
            _, parent = routes[pin]
            branch = [start]
            while branch[-1] != pin:
                branch.append(parent[branch[-1]])
            for a, b in zip(branch, branch[1:]):
                if a[2] == b[2]:
                    edges.add(min(a,b))
            points.update(branch)
        key = frozenset(points), frozenset(edges)
        if key not in seen:
            seen.add(key)
            yield points, edges


def access_cells(layout, terminal, original, pitch, macros):
    """Keep every original met2 tile that intersects a leaf's access shapes."""
    inst, pin = terminal.split(":")
    master = layout.kind(inst)
    if master not in macros:
        return set()
    segment = re.search(rf"^ +PIN {pin}\s+(.*?)^ +END {pin}$", macros[master], re.S | re.M)
    if not segment or re.findall(r"LAYER (\w+)", segment[1]) != ["met2"]:
        return set()
    x, y, orient = layout.instances[inst]
    width, height = layout.lef[master][:2]
    cells = set()
    for rect in re.findall(r"RECT (\S+) (\S+) (\S+) (\S+) ;", segment[1]):
        a, b, c, d = (round(float(v)*1000) for v in rect)
        if orient in ("S", "FN"):
            a, c = width-c, width-a
        if orient in ("S", "FS"):
            b, d = height-d, height-b
        cells.update((i,j,2) for i in range((x+a)//pitch, (x+c-1)//pitch+1)
                     for j in range((y+b)//pitch, (y+d-1)//pitch+1))
    return cells & original


def repair_leaf(layout, name, boxes, pitch, free, macros, model, *, die=None, minimum=0):
    """Screen high-fanout pulse routes by length, capacitance and worst sink resistance."""
    from surfing.pre_rc.guide import trace
    vertices, old = expand(boxes, pitch, die)
    keys = layout.graph["nets"][name]
    driver, = (k for k in keys if keys[k] == "output")
    row = dict(driver=driver, sinks=sorted(keys.keys()-{driver}), **{"class": "leaf"})
    cells = {k: access_cells(layout, k, vertices, pitch, macros) for k in keys}
    if not all(cells.values()):
        return None
    pins = set.union(*cells.values())
    excess = len(old) - hpwl([(x, y) for x, y, z in pins])
    if excess < minimum:
        return None
    x, y = layout.pin(driver)
    root = x//pitch, y//pitch, 2
    if root not in cells[driver] or len(pins) < 2:
        return None

    def forecast(rects):
        _, paths, _, profile = trace(layout, row, rects, pitch)
        cap = sum(a*b for a,b in zip(model["profile_ff"], profile, strict=True))
        resistance = max(sum(a*b for a,b in zip(model["resistance_ohm"], path, strict=True))
                         for path in paths.values())
        return round(cap, 6), round(resistance, 6)

    cap, resistance = forecast(boxes)
    item = dict(original_steps=len(old), terminals=sorted(pins), original_estimate_ff=cap,
                original_estimate_ohm=resistance)
    best = None
    for points, edges in leaf_trees(pins, root, free, old):
        if len(edges) > len(old)-4:
            continue
        if die and not interior(points, die, pitch):
            continue
        candidate = strips(points, edges, pitch)
        new_cap, new_res = forecast(candidate)
        score = (new_cap, new_res)
        if new_cap < cap and new_res <= resistance and (best is None or score < best[0]):
            best = score, candidate, edges
    if best is None:
        item["kept"] = "no shorter tree passed the wire load and resistance screen"
        return boxes, item
    (new_cap, new_res), candidate, edges = best
    for e in edges-old:
        if free[e] < 1:
            raise ValueError(f"leaf exceeds capacity on {name}")
        free[e] -= 1
    for e in old-edges:
        free[e] += 1
    item.update(repaired_steps=len(edges), repaired_estimate_ff=new_cap, repaired_estimate_ohm=new_res)
    return candidate, item


def interior(points, die, pitch):
    return all(0 < x < die[0]//pitch-1 and 0 < y < die[1]//pitch-1 for x, y, z in points)


def repair(layout, nets, pitch, free, leaf_inputs=None, *, edge_detours=None, die=None):
    expected = {net for net, pins in layout.graph["nets"].items() if len(pins) > 1}
    if expected != nets.keys():
        raise ValueError("guide net inventory differs from connected nets")
    if edge_detours is not None:
        if not die or edge_detours < 9:
            raise ValueError("edge detours require a die and at least nine excess steps")
        grid = tuple(max(p[i] for p in free)+1 for i in (0, 1))
        if grid != tuple(size//pitch for size in die):
            raise ValueError("die and capacity grid differ")

    def eligible(boxes):
        if any(b[4] < 2 for b in boxes):
            return False
        if edge_detours:
            return any(a == 0 or b == 0 or c == die[0] or d == die[1]
                       for a,b,c,d,z in boxes)
        return all(v%pitch == 0 for b in boxes for v in b[:4])

    result, revised = {}, nets.copy()
    def timing():
        pattern = r"p\d+_\d+_[bl]\d+" if edge_detours else r"p\d+_\d+_l\d+"
        for name, boxes in sorted(nets.items()):
            if (not re.fullmatch(pattern, name) or not eligible(boxes)
                    or len(expand(boxes,pitch,die)[1]) < 22):
                continue
            trial = repair_leaf(layout, name, boxes, pitch, free, *leaf_inputs,
                                die=die, minimum=edge_detours or 0)
            if trial:
                revised[name], result[name] = trial

    if leaf_inputs and edge_detours:
        # Give timing branches first choice of interior tracks on edge repairs.
        timing()
    candidates = []
    for name, boxes in nets.items():
        keys = layout.graph["nets"][name]
        if not re.fullmatch("[nt][0-9]+", name) or len(keys) > 3:
            continue
        pins = {(x//pitch, y//pitch, 2) for x, y in map(layout.pin, keys)}
        if len(pins) < 2 or not eligible(boxes):
            continue
        points, old = expand(boxes, pitch, die)
        excess = len(old) - hpwl([(x, y) for x, y, z in pins])
        if excess >= (edge_detours or 9) and pins <= points:
            candidates.append((-excess, name, pins, old))

    for neg_excess, name, pins, old in sorted(candidates):
        item = dict(original_steps=len(old), excess_steps=-neg_excess, terminals=sorted(pins))
        result[name] = item
        new = tree(pins, free, old)
        if not new or len(new[1]) > len(old)-4:
            item["kept"] = "no path saves four steps within capacity"
            continue
        points, edges = new
        if edge_detours and not interior(points, die, pitch):
            item["kept"] = "new tree still touches a die edge"
            continue
        if not pins <= points or any(free[e] < 1 for e in edges-old):
            raise ValueError(f"lost terminal or exceeded capacity on {name}")
        revised[name] = strips(points, edges, pitch)
        for e in edges-old:
            free[e] -= 1
        for e in old-edges:
            free[e] += 1
        item["repaired_steps"] = len(edges)
    if leaf_inputs and not edge_detours:
        timing()
    return revised, result


def run(folder, verify=False):
    original = (folder/"route.guide").read_text()
    nets = parse(original)
    if serialize(nets) != original:
        raise ValueError("unexpected guide format")
    pitch, free = capacity((folder/"capacity.tsv").read_text())
    leaf_inputs = None
    if (folder/"leaf_guides").is_file():
        from surfing.pre_rc.guide import DEFAULT
        macros = dict(re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$",
                                 (folder/"cells.lef").read_text(), re.S | re.M))
        leaf_inputs = macros, json.loads(DEFAULT.read_text())
    options = {}
    if (folder/"edge_detours").is_file():
        options = dict(edge_detours=int((folder/"edge_detours").read_text()), die=die_size(folder))
    repaired, changes = repair(placement(folder), nets, pitch, free, leaf_inputs, **options)
    revised = serialize(repaired)
    info = dict(pitch_nm=pitch, nets=len(nets), candidates=changes,
                changed=sorted(k for k in nets if repaired[k] != nets[k]),
                sha256={name:digest(folder/name) for name in
                        ("graph.json", "cells.lef", "placed.def", "capacity.tsv", "route.guide")})
    target = folder/"repaired.guide"
    if not verify:
        target.write_text(revised)
    info["sha256"][target.name] = digest(target)
    if options:
        info["sha256"]["edge_detours"] = digest(folder/"edge_detours")
    if leaf_inputs:
        info["sha256"]["leaf_guides"] = digest(folder/"leaf_guides")
        info["sha256"][DEFAULT.name] = digest(DEFAULT)
    record = folder/"repairs.json"
    if verify:
        actual = parse((folder/"imported.guide").read_text())
        if (revised != target.read_text() or actual.keys() != repaired.keys() or
                any(Counter(actual[k]) != Counter(repaired[k]) for k in actual) or
                json.dumps(info, indent=2)+"\n" != record.read_text()):
            raise ValueError("guide import or repair inputs changed")
    else:
        record.write_text(json.dumps(info, indent=2)+"\n")
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    info = run(args.folder, args.verify)
    print("Verified" if args.verify else "Repaired", info["changed"], "of", info["nets"], "nets")
