"""Estimate wire RC after global routing, before detailed routing."""

from collections import Counter
import heapq
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_repairs.guides import LAYERS, expand, parse
from surfing.pre_rc.estimate import HERE, Placement, check_values, terminals

# SKY130 HD met2 to met5 wire RC and via2 through via4 resistances.
RAW = dict(cap_ff=[.136233, .214962, .148128, .154087, 0., 0., 0.],
           resistance_ohm=[.8929, .1567, .1567, .01781, 3.368786, .376635, .0058])
DEFAULT = HERE / "guide_inset.json"


def paths_from(start, nodes, edges):
    """Count planar steps and layer changes on shortest grid paths."""
    queue = [(0, start, (0,)*7)]
    seen = {}
    while queue:
        cost, p, counts = heapq.heappop(queue)
        if p in seen:
            continue
        seen[p] = counts
        x, y, z = p
        for s in (-1, 1):
            planar = x + s*(z%2), y + s*(1-z%2), z
            if min(p, planar) in edges:
                next_counts = list(counts)
                next_counts[z-2] += 1
                heapq.heappush(queue, (cost+10, planar, tuple(next_counts)))
            via = x, y, z+s
            if via in nodes:
                next_counts = list(counts)
                low = min(z, z+s)
                if low >= 2:
                    next_counts[low+2] += 1
                heapq.heappush(queue, (cost+1, via, tuple(next_counts)))
    if seen.keys() != nodes:
        raise ValueError("disconnected global route")
    return seen


def lengths(counts, xy, grid, pitch):
    """Replace the quantized pin span with its exact value on each axis."""
    values = list(counts)
    for axis in (0, 1):
        a, b = 1-axis, 3-axis
        steps = counts[a] + counts[b]
        coords = [p[axis] for p in xy]
        coarse = [p[axis] for p in grid]
        extra = steps - (max(coarse) - min(coarse))
        if extra < 0:
            raise ValueError("guide cannot span pins")
        length = (max(coords) - min(coords) + extra*pitch)/1000
        # Routes within a grid cell have no planar edges. Assume met2/met3.
        values[a] = length*counts[a]/steps if steps else length
        values[b] = length-values[a]
    return values


def trace(layout, row, boxes, pitch):
    # The last grid cells at the die edge can include a partial extra pitch.
    cells = [(a, b, c//pitch*pitch, d//pitch*pitch, z) for a, b, c, d, z in boxes]
    nodes, edges = expand(cells, pitch)
    if any(z < 2 for x, y, z in edges):
        raise ValueError("unexpected preferred layer below met2")
    keys = [row["driver"], *row["sinks"]]
    xy = [layout.pin(k) for k in keys]
    grid = []
    for key, (x, y) in zip(keys, xy, strict=True):
        # Pin access can choose a legal point across a grid cell boundary.
        layer = LAYERS.index(layout.ports[key][0]) if key in layout.ports else 2
        dist, _, point = min((abs(x//pitch-a)+abs(y//pitch-b), abs(layer-z), (a, b, z))
                             for a, b, z in nodes)
        if dist > 2:
            raise ValueError(f"no access near {key}")
        grid.append(point)
    seen = paths_from(grid[0], nodes, edges)
    path = {key: lengths(seen[grid[i]], [xy[0], xy[i]], [grid[0], grid[i]], pitch)
            for i, key in enumerate(keys[1:], 1)}
    layers = Counter(z for x, y, z in edges)
    vias = Counter(z for x, y, z in nodes if (x, y, z+1) in nodes)
    counts = [layers[z] for z in range(2, 6)] + [vias[z] for z in range(2, 5)]
    spans = [max(axis)-min(axis) for axis in zip(*xy)]
    box = [v/1000 for v in spans]
    length = lengths(counts, xy, grid, pitch)
    detour = max(0., sum(length[:4])-sum(box))
    # One trip around a blocked grid edge costs two extra steps. Keep
    # this quantization-sensitive term separate from longer detours.
    local = min(detour, 2*pitch/1000)
    profile = ([0., 0.]*3) + [local, detour-local]
    slot = (4 if len(keys) > 3 else
            2 if row["class"] in ("stored_output", "other_inputs") else 0)
    profile[slot:slot+2] = box
    return length, path, len(edges), profile


def features(folder, guide):
    layout = Placement(folder)
    boxes = parse((Path(folder)/guide).read_text())
    loaded = {n for n, pins in layout.graph["nets"].items() if len(pins) > 1}
    if boxes.keys() != loaded:
        raise ValueError("guide differs from loaded net inventory")
    pitch = Counter(min(c-a, d-b) for rows in boxes.values()
                    for a, b, c, d, z in rows).most_common(1)[0][0]
    if pitch <= 0:
        raise ValueError("invalid guide pitch")
    for net, rectangles in boxes.items():
        row = terminals(layout, net)
        lengths_um, path, steps, profile = trace(layout, row, rectangles, pitch)
        row.update(length_um=sum(lengths_um[:4]), guide_steps=steps)
        yield net, row, lengths_um, path, profile


def predict(folder, model=DEFAULT, *, guide="route.guide"):
    """Predict from placement and the supplied global guide without detailed routes."""
    if isinstance(model, (str, Path)):
        model = json.loads(Path(model).read_text())
    model = RAW if model is None else model
    rc, sink_r = {}, {}
    for net, row, lengths_um, path, profile in features(folder, guide):
        if "profile_ff" in model:
            cap = sum(c*l for c, l in zip(model["profile_ff"], profile, strict=True))
        else:
            cap = sum(c*l for c, l in zip(model["cap_ff"], lengths_um, strict=True))
        r = {pin: sum(c*l for c, l in zip(model["resistance_ohm"], wire, strict=True))
             for pin, wire in path.items()}
        check_values(net, cap, r)
        if sink_r.keys() & r.keys():
            raise ValueError(f"invalid guide prediction on {net}")
        row.update(cap_ff=cap, max_res_ohm=max(r.values()))
        rc[net] = row
        sink_r.update(r)
    return dict(rc=rc, sink_r=sink_r)
