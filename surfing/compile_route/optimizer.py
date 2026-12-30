"""Improve a legal plan by local RC, paired-rail and wire-density changes."""

from bisect import bisect_left, insort
from collections import defaultdict
from math import isfinite
from random import Random

from surfing.compile_rc import Scorer, net_cost, pair_cost
from surfing.grouping.place import Rows
from surfing.pack_rows.place import DX, DY
from .place import landing


def _check(layout):
    rows = Rows(layout)
    for y, row in rows.row.items():
        if any(b[0] - a[1] == DX for a, b in zip(row, row[1:])):
            raise ValueError(f"one-site gap on row at y={y}")
    return rows


class Sites:
    """Index free intervals and swappable neighbors by row, in nanometers."""

    def __init__(self, layout):
        self.layout = layout
        rows = _check(layout)
        self.width = rows.width
        self.orient = rows.orient
        self.heights = sorted(rows.row)
        self.rows = {y: [(*row[0], ""), (*row[-1], "")] for y, row in rows.row.items()}
        for k, (x, y, _) in layout.instances.items():
            self.rows[y].append((x, x + self.width[k], k))
        for row in self.rows.values():
            row.sort()

    def move(self, proposal):
        for k in proposal:
            x, y, _ = self.layout.instances[k]
            row = self.rows[y]
            row.pop(bisect_left(row, (x, x + self.width[k])))
        for k, (x, y, _) in proposal.items():
            insort(self.rows[y], (x, x + self.width[k], k))
        self.layout.instances.update(proposal)

    def pose(self, x, y, mirror):
        return x, y, (("FS", "S") if self.orient[y] == "FS" else ("N", "FN"))[mirror]

    def exchange(self, a, b):
        """Fit each master in the other's vacancy, including unequal adjacent widths."""
        x, y, _ = self.layout.instances[a]
        u, v, _ = self.layout.instances[b]
        i = bisect_left(self.rows[y], (x, x + self.width[a]))
        j = bisect_left(self.rows[v], (u, u + self.width[b]))
        if y == v and abs(i - j) == 1:
            if i < j:
                return (u + self.width[b] - self.width[a], v), (x, y)
            return (u, v), (x + self.width[a] - self.width[b], y)

        def fit(row, index, w):
            start, end, _ = row[index]
            target = ((start + end - w) // (2 * DX)) * DX
            return landing(row[index - 1][1], row[index + 1][0], w, target, DX)

        first = fit(self.rows[v], j, self.width[a])
        second = fit(self.rows[y], i, self.width[b])
        if first is not None and second is not None:
            return (first, v), (second, y)

    def candidates(self, k, tx, ty):
        """Consider nearby openings and exchanges at both the target and current rows."""
        ox, oy, orient = self.layout.instances[k]
        w = self.width[k]
        target = round(tx / DX) * DX
        row = self.rows[oy]
        idx = bisect_left(row, (ox, ox + w))
        occupant = row.pop(idx)
        openings, neighbors = set(), set()
        try:
            for x, y in ((target, ty), (ox, oy)):
                pos = bisect_left(self.heights, y)
                for v in self.heights[max(0, pos - 2):pos + 2]:
                    r = self.rows[v]
                    j = bisect_left(r, (x + w // 2,))
                    for i in range(max(1, j - 2), min(len(r), j + 3)):
                        a = landing(r[i - 1][1], r[i][0], w, target, DX)
                        if a is not None and (a, v) != (ox, oy):
                            openings.add((abs(target - a) + abs(ty - v), a, v))
                        left, right, name = r[i]
                        if name and name not in self.layout.fixed:
                            dist = abs(target + w // 2 - (left + right) // 2) + abs(ty - v)
                            neighbors.add((dist, name))
        finally:
            row.insert(idx, occupant)

        flip = orient in ("FN", "S")
        yield {k: self.pose(ox, oy, not flip)}
        for _, x, y in sorted(openings)[:4]:
            for mirror in (False, True):
                yield {k: self.pose(x, y, mirror)}
        tried = 0
        for _, name in sorted(neighbors)[:8]:
            positions = self.exchange(k, name)
            if positions is not None:
                p, q = positions
                other = self.layout.instances[name][2] in ("FN", "S")
                for mirror in (flip, not flip):
                    yield {k: self.pose(*p, mirror), name: self.pose(*q, other)}
                tried += 1
                if tried == 3:
                    break


# Use square bins two cell rows high. Expand each pin box by half a row on
# every edge so that a horizontal or vertical wire contributes finite density.
BIN = 2 * DY


def _segments(low, high):
    a, b = low - DY // 2, high + DY // 2
    while a < b:
        i = a // BIN
        end = min(b, (i + 1) * BIN)
        yield i, end - a
        a = end


def demand(layout, row):
    """Distribute a rectilinear tree's estimated length (µm) over its pin box."""
    x, y = zip(layout.pin(row["driver"]), *(layout.pin(pin) for pin in row["sinks"]))
    left, right, bottom, top = min(x), max(x), min(y), max(y)
    density = row["length_um"] / ((right - left + DY) * (top - bottom + DY))
    height = list(_segments(bottom, top))
    return {(i, j): density * w * h for i, w in _segments(left, right) for j, h in height}


class Costs:
    """Keep net, pair and congestion deltas local to an exchange."""

    def __init__(self, layout):
        self.layout = layout
        self.scorer = Scorer(layout)
        self.row = self.scorer.rows()
        self.pairs = self.scorer.groups["pairs"]
        self.owner = {n: t for t, f in self.pairs.items() for n in (t, f)}
        self.leaves = self.scorer.groups["timing"].keys()
        self.nets = {k: sorted(set(pins.values()) & self.row.keys())
                     for k, (_, pins) in layout.graph["cells"].items()}
        self.bins = defaultdict(float)
        self.boxes = {}
        for n, row in self.row.items():
            self.boxes[n] = demand(layout, row)
            for key, length in self.boxes[n].items():
                self.bins[key] += length
        self.limits = self.peaks()

    def peaks(self):
        def maximum(group, key):
            return max((self.row[n][key] for n in group), default=0.)
        return dict(rail_ff=maximum(self.owner, "cap_ff"),
                    rail_ohm=maximum(self.owner, "max_res_ohm"),
                    pair_ff=max((pair_cost(self.row[t], self.row[n]) for t, n in self.pairs.items()),
                                default=0.),
                    leaf_ff=maximum(self.leaves, "cap_ff"))

    def report(self):
        hot = sorted(((-w, key) for key, w in self.bins.items() if w > 0.))[:5]
        return dict(**self.peaks(), hpwl_um=sum(r["hpwl_um"] for r in self.row.values()),
                    bin_nm=BIN, sum_squared_um2=sum(d*d for d in self.bins.values()),
                    hot_bins=[dict(x_nm=x*BIN, y_nm=y*BIN, length_um=round(-w, 5))
                              for w, (x, y) in hot])

    def target(self, k):
        """Pull each pin toward its peers, weighted by that net's electrical cost."""
        ox, oy, _ = self.layout.instances[k]
        col = row = total = 0.
        for pin, n in sorted(self.layout.graph["cells"][k][1].items()):
            if n not in self.row:
                continue
            own = k + ":" + pin
            x, y = self.layout.pin(own)
            w = net_cost(self.row[n]) / len(self.row[n]["sinks"])
            for p in sorted(self.layout.graph["nets"][n]):
                if p != own:
                    a, b = self.layout.pin(p)
                    col += w * (a - x)
                    row += w * (b - y)
                    total += w
        return (ox + col / total, oy + row / total) if total else (ox, oy)

    def evaluate(self, proposal, weight):
        """The temporary poses are installed. Compute exact changes for their incident nets."""
        nets = sorted({n for k in proposal for n in self.nets[k]})
        changed = {n: self.scorer.row(n) for n in nets}
        limits = self.limits
        delta = 0.
        for n, row in changed.items():
            if n in self.owner and (row["cap_ff"] > limits["rail_ff"]
                                    or row["max_res_ohm"] > limits["rail_ohm"]):
                return
            if n in self.leaves and row["cap_ff"] > limits["leaf_ff"]:
                return
            delta += net_cost(row) - net_cost(self.row[n])
        for t in sorted({self.owner[n] for n in nets if n in self.owner}):
            f = self.pairs[t]
            pair = pair_cost(changed.get(t, self.row[t]), changed.get(f, self.row[f]))
            if pair > limits["pair_ff"]:
                return
            delta += pair - pair_cost(self.row[t], self.row[f])
        if delta >= -1e-9:
            return

        boxes, shifts = {}, defaultdict(float)
        for n, row in changed.items():
            boxes[n] = demand(self.layout, row)
            for key, value in boxes[n].items():
                shifts[key] += value
            for key, value in self.boxes[n].items():
                shifts[key] -= value
        density = sum(v * (v + 2*self.bins.get(k, 0.)) for k, v in shifts.items())
        return delta + weight * density, changed, boxes, shifts

    def apply(self, change):
        _, changed, boxes, shifts = change
        self.row.update(changed)
        self.boxes.update(boxes)
        for key, shift in shifts.items():
            self.bins[key] += shift


def _trial(layout, costs, weight, proposal):
    old = {k: layout.instances[k] for k in proposal}
    layout.instances.update(proposal)
    try:
        return costs.evaluate(proposal, weight)
    finally:
        layout.instances.update(old)


def _sweep(layout, sites, costs, weight, order):
    # The worker only ranks proposals. Verify every winning score against the
    # ordinary evaluator before applying its exact net, pair and bin changes.
    if len(order) >= 512:
        from .sweep import batches
        with batches(costs, weight) as scores:
            return _search(layout, sites, costs, weight, order, scores)
    return _search(layout, sites, costs, weight, order)


def _search(layout, sites, costs, weight, order, scores=None):
    moves = swaps = trials = 0
    for name in order:
        best, change, value = None, None, 0.
        proposals = list(sites.candidates(name, *costs.target(name)))
        trials += len(proposals)
        if scores is None:
            for proposal in proposals:
                trial = _trial(layout, costs, weight, proposal)
                if trial is not None and trial[0] < value:
                    best, change, value = proposal, trial, trial[0]
        else:
            for proposal, result in zip(proposals, scores(proposals), strict=True):
                if result is not None and result < value:
                    best, value = proposal, result
            if best:
                change = _trial(layout, costs, weight, best)
                if change is None or change[0] != value:
                    raise ValueError(f"inconsistent placement score at {name}")
        if best:
            sites.move(best)
            costs.apply(change)
            moves += len(best) == 1
            swaps += len(best) == 2
    return dict(trials=trials, moves=moves, swaps=swaps)


def _score(layout, score):
    metrics = score(layout)
    if not isfinite(metrics["cost"]) or metrics["cost"] < 0:
        raise ValueError("expected finite nonnegative placement cost")
    return metrics


def optimize(layout, *, score, seed=37):
    """Improve a legal Seed in place and report before and after estimates.

    The full score is authoritative. Every accepted placement keeps row
    orientation, cell widths, chain anchors, pin assignments and filler space.
    """
    sites = Sites(layout)
    start, ports = layout.instances.copy(), layout.ports.copy()
    before = _score(layout, score)
    costs = Costs(layout)
    bins = costs.report()
    # Price the initial sum of squared wire densities at a tenth of RC cost.
    weight = .1 * before["cost"] / max(1., bins["sum_squared_um2"])
    order = sorted(start.keys() - layout.fixed)
    rng = Random(seed)
    sweeps = []
    for _ in range(3):
        rng.shuffle(order)
        order.sort(key=lambda k: -max((net_cost(costs.row[n]) for n in costs.nets[k]), default=0.))
        costs.limits = costs.peaks()
        progress = _sweep(layout, sites, costs, weight, order)
        sweeps.append(progress)
        if not progress["moves"] + progress["swaps"]:
            break
    after = _score(layout, score)
    layout.place_ports()
    relocated = _score(layout, score)
    if relocated["cost"] < after["cost"]:
        after = relocated
    else:
        layout.ports.update(ports)
    accepted = after["cost"] < before["cost"]
    if not accepted:
        layout.instances.update(start)
        layout.ports.update(ports)
        after = before
    _check(layout)
    return dict(seed=seed, movable=len(order), sweeps=sweeps, accepted=accepted,
                before=before, after=after, demand_before=bins, demand_after=Costs(layout).report())
