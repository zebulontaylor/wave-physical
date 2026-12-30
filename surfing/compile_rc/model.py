"""Pin-to-pin wire estimates on mutable compiler placements. Units are µm, fF and Ω."""

from collections import defaultdict
import json
from math import fsum
import re

from surfing.pre_rc import estimate

MODEL = json.loads(estimate.DEFAULT.read_text())
# Rounded 90th percentiles of loaded wire C in the independent dot4_inset fit route.
SCALES = {"transmitter": 10., "logic": 11., "ladder": 3., "tap": 3.,
          "branch": 20., "leaf": 20., "root_clock": 28., "other_inputs": 21.,
          "clear": 21., "stored_output": 7.}


def groups(layout):
    """Map each positive rail to its complement and each pulse leaf to its driven pairs."""
    graph = layout.graph
    pairs = {}
    timing = defaultdict(list)
    for net in sorted(graph["nets"]):
        if not re.fullmatch(r"t\d+", net):
            continue
        other = "n"+net[1:]
        if other not in graph["nets"]:
            raise ValueError(f"missing complementary rail for {net}")
        pairs[net] = other
        branch = graph["branches"].get("f"+net[1:])
        if branch:
            timing[branch[0]].append(net)
        elif graph.get("topology") == "compiled":
            # Both TX2 pairs launch on the first pair's pulse.
            driver, = (p for p,r in graph["nets"][net].items() if r == "output")
            kind, pins = graph["cells"][driver.split(":")[0]]
            if kind == "surf_tx2":
                timing[pins["launch"]].append(net)
    return dict(pairs=pairs, timing=dict(sorted(timing.items())))


def net_cost(row):
    """A smooth placement penalty, including a load tail and a wire delay term."""
    if row is None:
        return 0.
    c = row["cap_ff"]
    return c*(1. + c/SCALES[row["class"]] + row["max_res_ohm"]/1000.)


def pair_cost(trow, nrow):
    """Additional cost of unequal electrical loads on the same dual-rail output."""
    return abs(trow["cap_ff"]-nrow["cap_ff"])


def _metadata(layout, net):
    pins = layout.graph["nets"][net]
    if len(pins) == 1:
        return None
    row = estimate.terminals(layout, net)
    # The fitted model already recognizes multi-pair transmitters.
    cell = row["driver"].partition(":")[0]
    if cell in layout.graph["cells"] and layout.graph["cells"][cell][0] == "surf_tx":
        row["class"] = "transmitter"
    return row


def _tree(points):
    """Rectilinear spanning tree with coordinate tie breaks and O(n²) fanout work."""
    root = points[0]
    seen = {root: (0, 0)}
    pending = dict.fromkeys(set(points[1:])-{root})
    source = root
    total_x = total_y = 0
    while pending:
        x, y = source
        for p, best in pending.items():
            trial = (abs(x-p[0])+abs(y-p[1]), source, p)
            if best is None or trial < best:
                pending[p] = trial
        _, parent, source = min(pending.values())
        del pending[source]
        dx, dy = abs(source[0]-parent[0]), abs(source[1]-parent[1])
        px, py = seen[parent]
        seen[source] = px+dx, py+dy
        total_x += dx
        total_y += dy
    return total_x, total_y, [seen[p] for p in points[1:]]


def _row(layout, meta):
    if meta is None:
        return None
    sinks = meta["sinks"]
    x, y = layout.pin(meta["driver"])
    points = [layout.pin(s) for s in sinks]
    if len(points) == 1:
        dx, dy = abs(points[0][0]-x), abs(points[0][1]-y)
        span = dx+dy
        paths = [(dx, dy)]
    else:
        xs, ys = zip((x, y), *points)
        dx, dy = max(xs)-min(xs), max(ys)-min(ys)
        span = dx+dy
        if len(points) == 2:
            # Median Steiner point. Each individual path is Manhattan-shortest.
            paths = [(abs(a-x), abs(b-y)) for a, b in points]
        else:
            dx, dy, paths = _tree([(x, y), *points])
    cx, cy = MODEL[estimate.group(meta["class"], len(sinks))]
    rx, ry, via = MODEL["resistance_ohm"]
    sink_r = {s: (rx*a+ry*b)/1000 + (2*via if a else 0.)
              for s, (a, b) in zip(sinks, paths, strict=True)}
    return dict(meta, sink_r=sink_r, max_res_ohm=max(sink_r.values()), cap_ff=(cx*dx+cy*dy)/1000,
                hpwl_um=span/1000, length_um=(dx+dy)/1000)


def estimate_net(layout, net):
    """Return a single wire including per-sink resistance, or None for an unused output."""
    return _row(layout, _metadata(layout, net))


class Scorer:
    """Reuse connectivity across cell moves. Rebuild when changing the graph."""

    def __init__(self, layout):
        self.layout = layout
        self.meta = {n:_metadata(layout, n) for n in sorted(layout.graph["nets"])}
        self.groups = groups(layout)

    def row(self, net):
        return _row(self.layout, self.meta[net])

    def cost(self, net):
        return net_cost(self.row(net))

    def rows(self):
        return {n:self.row(n) for n, m in self.meta.items() if m is not None}


def summary(rows, pairs):
    base = fsum(net_cost(row) for row in rows.values())
    delta = [pair_cost(rows[t], rows[n]) for t, n in pairs.items()]
    imbalance = fsum(delta)
    return dict(cost=base+imbalance, net_cost=base, pair_cost=imbalance,
                nets=len(rows), sinks=sum(len(r["sinks"]) for r in rows.values()),
                wire_ff=fsum(r["cap_ff"] for r in rows.values()),
                length_um=fsum(r["length_um"] for r in rows.values()),
                peak_ff=max(r["cap_ff"] for r in rows.values()),
                max_res_ohm=max(r["max_res_ohm"] for r in rows.values()),
                max_pair_delta_ff=max(delta, default=0.))


def score(layout):
    """Minimize this placement cost. Detailed risk diagnostics are separate."""
    scorer = Scorer(layout)
    return summary(scorer.rows(), scorer.groups["pairs"])
