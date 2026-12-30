"""Estimate grounded wire capacitance and sink resistance from placement."""

import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
DEFAULT = HERE / "inset.json"
sys.path.insert(0, str(HERE.parents[1]))
from surfing.grouping.group import Placement
from surfing.compact_rc.loads import driver_class

# OpenROAD sky130hd.rc, met3 horizontal, met2 vertical, via2. Convert pF and
# kΩ to fF and Ω. Wire coefficients are per µm and via R is per transition.
RAW = dict(cap_ff=[.214962, .136233], resistance_ohm=[.1567, .8929, 3.368786])


def geometry(points):
    """Given driver then sinks in nm, return net and path (x,y) lengths in µm."""
    if len(points) <= 3:
        # The median junction is an exact rectilinear Steiner tree for three
        # terminals. Each driver-to-sink path has its direct Manhattan length.
        xs, ys = zip(*points)
        x, y = points[0]
        paths = [(abs(a-x)/1000, abs(b-y)/1000) for a, b in points[1:]]
        return ((max(xs)-min(xs))/1000, (max(ys)-min(ys))/1000), paths

    # Prim's algorithm, rooted at the driver. Break ties by endpoint
    # coordinates so a different netlist ordering gives the same lengths.
    tree = {points[0]: (0, 0)}
    left = set(points[1:]) - tree.keys()
    total_x = total_y = 0
    while left:
        _, p, q = min((abs(a-x)+abs(b-y), (x, y), (a, b))
                      for x, y in tree for a, b in left)
        dx, dy = abs(q[0]-p[0]), abs(q[1]-p[1])
        total_x += dx
        total_y += dy
        tree[q] = tree[p][0]+dx, tree[p][1]+dy
        left.remove(q)
    paths = [(tree[q][0]/1000, tree[q][1]/1000) for q in points[1:]]
    return (total_x/1000, total_y/1000), paths


def group(label, count):
    if label in ("stored_output", "other_inputs"):
        return "io_cap_ff"
    if count > 2:
        return "tree_cap_ff"
    return "cap_ff"


def terminals(layout, net):
    pins = layout.graph["nets"][net]
    driver, = (pin for pin, role in pins.items() if role == "output")
    sinks = sorted(pin for pin, role in pins.items() if role == "input")
    if not sinks or len(sinks)+1 != len(pins):
        raise ValueError(f"invalid loaded net {net}")
    label = "clear" if net == "clear" else driver_class(layout.graph, net)
    return {"class": label, "driver": driver, "sinks": sinks}


def check_values(net, cap, paths):
    if any(not math.isfinite(v) or v <= 0 for v in (cap, *paths.values())):
        raise ValueError(f"invalid wire RC or coincident terminals on {net}")


def estimate_net(layout, net, model):
    """Score one loaded net of a mutable Placement using a coefficient dict."""
    model = RAW if model is None else model
    row = terminals(layout, net)
    sinks = row["sinks"]
    (dx, dy), paths = geometry([layout.pin(p) for p in [row["driver"], *sinks]])
    cx, cy = model.get(group(row["class"], len(sinks)), model["cap_ff"])
    rx, ry, rv = model["resistance_ohm"]
    cap = dx*cx + dy*cy
    # Approximate one trip from met2 up to met3 and back for horizontal runs.
    r = {pin: rx*x + ry*y + rv*(2 if x else 0) for pin, (x, y) in zip(sinks, paths, strict=True)}
    check_values(net, cap, r)
    row.update(length_um=dx+dy, cap_ff=cap, max_res_ohm=max(r.values()))
    return row, r


def predict(trial_dir, model=DEFAULT):
    """Read only the placement and coefficients. Pass None for platform RC."""
    if isinstance(model, (str, Path)):
        model = json.loads(Path(model).read_text())
    layout = Placement(trial_dir)
    rc, sink_r = {}, {}
    for net, pins in layout.graph["nets"].items():
        if len(pins) > 1:
            rc[net], paths = estimate_net(layout, net, model)
            if paths.keys() & sink_r.keys():
                raise ValueError(f"duplicate sink on {net}")
            sink_r.update(paths)
    return dict(rc=rc, sink_r=sink_r)
