"""Spread movable cells and reserve pin escape space without moving clock anchors."""

from collections import Counter, defaultdict
from copy import deepcopy
from itertools import pairwise

from surfing.compile_rc import net_cost, pair_cost, score
from surfing.grouping.place import Rows, _boxes, _cost, _target, clear_gaps
from surfing.pack_rows.place import DX, DY

from .optimizer import Costs, Sites, _sweep
from .place import NoFit, polish
from .planner import legal

# The SKY130 global router uses fifteen metal-2 pitches per square.
GRID = 15 * DX


def pressure(layout):
    """Measure pin crowding and local directional cuts in routing grid windows."""
    step = GRID
    touches, lengths = Counter(), Counter()
    pins, xcuts, ycuts = Counter(), Counter(), Counter()
    horizontal, vertical = Counter(), Counter()

    def cut(axis, axis_bins, all_bins, coords):
        a, b = min(axis), max(axis)
        low, high = min(coords) // step, max(coords) // step
        share = 1 / (high - low + 1)
        for i in range(a // step + 1, b // step + 1):
            all_bins[i] += 1
            for j in range(low, high + 1):
                axis_bins[i, j] += share

    for terms in layout.graph["nets"].values():
        points = [layout.pin(pin) for pin in terms]
        if len(points) < 2:
            continue
        x, y = zip(*points)
        pins.update((a // step, b // step) for a, b in points)
        cut(x, xcuts, horizontal, y)
        cut(y, ycuts, vertical, x)
        for pos, value in footprint(points).items():
            touches[pos] += 1
            lengths[pos] += value

    def peak(bins):
        return round(max(bins.values(), default=0), 5)

    def squared(bins):
        return round(sum(n * n for n in bins.values()), 3)

    n = max(1, round(0.05 * (int((layout.graph["core_um"] + 20) * 1000) // step) ** 2))
    return {
        "bin_nm": step,
        "peak_boxes": peak(touches),
        "peak_demand": peak(lengths),
        "highest_five_percent_mean": round(sum(sorted(lengths.values(), reverse=True)[:n]) / n, 5),
        "demand_sum_squared": squared(lengths),
        "peak_pins": peak(pins),
        "pin_sum_squared": squared(pins),
        "peak_horizontal": peak(xcuts),
        "peak_vertical": peak(ycuts),
        "horizontal_sum_squared": squared(xcuts),
        "vertical_sum_squared": squared(ycuts),
        "max_full_height": peak(horizontal),
        "max_full_width": peak(vertical),
    }


def warp(values, lo, hi, weights, alpha):
    """Blend each original coordinate with its cumulative pin and area quantile."""
    masses = Counter()
    for k, v in values.items():
        masses[v] += weights[k]
    total, before, mapped = sum(masses.values()), 0, {}
    for x, mass in sorted(masses.items()):
        target = lo + (hi - lo) * (before + 0.5 * mass) / total
        mapped[x] = x + alpha * (target - x)
        before += mass
    return {k: mapped[v] for k, v in values.items()}


def redistribute(layout):
    """Use free row intervals in order of displacement from warped coordinates."""
    rows = Rows(layout)
    width = dict(rows.width)
    heights = sorted(rows.row)
    low, high = rows.row[heights[0]][0][0], rows.row[heights[0]][-1][0]
    names = sorted(layout.instances.keys() - layout.fixed)
    pads = {k: max(2, round(len(layout.graph["cells"][k][1]) / 4)) for k in names}
    weights = {k: width[k] // DX + pads[k] for k in names}
    x = {k: layout.instances[k][0] + width[k] / 2 for k in names}
    y = {k: layout.instances[k][1] for k in names}
    tx = warp(x, low, high, weights, 0.45)
    ty = warp(y, heights[0] - DY / 2, heights[-1] + DY / 2, weights, 0.45)
    for k in names:
        rows.remove(k, *layout.instances[k][:2])

    for k in sorted(names, key=lambda k: (-weights[k], ty[k], tx[k], k)):
        target = round((tx[k] - width[k] / 2) / DX) * DX
        best = None
        for v in sorted(heights, key=lambda v: abs(v - ty[k])):
            dy2 = (ty[k] - v) ** 2
            if best and dy2 > best[0]:
                break
            row = rows.row[v]
            for a, b in pairwise(row):
                left = a[1]
                right = b[0] - pads[k] * DX
                if right - left < width[k]:
                    continue
                u = min(max(target, left), right - width[k])
                trial = ((u - target) ** 2 + dy2, v, u)
                if best is None or trial < best:
                    best = trial
        if not best:
            raise NoFit(f"no space for {k} with {pads[k]} sites reserved")
        _, v, u = best
        rows.width[k] += pads[k] * DX
        rows.add(k, u, v)
        mirror = layout.instances[k][2] in ("FN", "S")
        orient = ("FS", "S") if rows.orient[v] == "FS" else ("N", "FN")
        layout.instances[k] = (u, v, orient[mirror])
    # Refit within the padded rows. Charge for extra terminals above
    # six per routing box, relative to all other terminals in that box.
    load = Counter()
    views = {}
    for k in layout.instances:
        _, _, pins = layout.lef[layout.kind(k)]
        views[k] = [(pins[p][0], pins[p][1]) for p in layout.graph["cells"][k][1]]

    def bins(k, x, y, o):
        w = width[k]
        return [
            (
                (x + (w - a if o in ("S", "FN") else a)) // GRID,
                (y + (DY - b if o in ("S", "FS") else b)) // GRID,
            )
            for a, b in views[k]
        ]

    for k, pose in layout.instances.items():
        load.update(bins(k, *pose))
    for order in (names, names[::-1]):
        for k in order:
            boxes = _boxes(layout, k)
            x0 = _target([(w, a, b) for w, a, b, _, _, _, _ in boxes])
            y0 = _target([(w, a, b) for w, _, _, a, b, _, _ in boxes])
            old = layout.instances[k]
            rows.remove(k, *old[:2])
            load.subtract(bins(k, *old))

            def cost(x, y, o, k=k, boxes=boxes):
                base = _cost(boxes, x, y, o) + 70 * ((x - tx[k] + width[k] / 2) ** 2 + (y - ty[k]) ** 2)
                damage = 0
                for region, n in Counter(bins(k, x, y, o)).items():
                    a = load[region]
                    damage += max(a + n - 6, 0) ** 2 - max(a - 6, 0) ** 2
                return base + 8 * DY**2 * damage

            v0 = old[1]
            best = cost(*old), old
            for u, v, o in rows.nearby(rows.width[k], x0, y0):
                if abs(v0 - v) > 3 * DY:
                    continue
                for orientation in ("N", "FN") if o == "N" else ("FS", "S"):
                    best = min(best, (cost(u, v, orientation), (u, v, orientation)))
            layout.instances[k] = best[1]
            rows.add(k, *best[1][:2])
            load.update(bins(k, *best[1]))
    polish(layout, clear_gaps)
    layout.place_ports()


def footprint(points):
    """Divide the cut count of a net equally over all boxes it touches."""
    x, y = zip(*points)
    a, b, c, d = min(x) // GRID, max(x) // GRID, min(y) // GRID, max(y) // GRID
    value = (b - a + d - c) / ((b - a + 1) * (d - c + 1))
    return {(u, v): value for u in range(a, b + 1) for v in range(c, d + 1)}


def load(layout, row):
    pts = [layout.pin(p) for p in [row["driver"], *row["sinks"]]]
    boxes = {pos: 0.35 + value for pos, value in footprint(pts).items()}
    for x, y in pts:
        boxes[x // GRID, y // GRID] += 0.5
    return boxes


class GridCosts(Costs):
    """Combine wire RC with a sixth-power penalty for crowded routing boxes."""

    def __init__(self, layout):
        super().__init__(layout)
        self.bins.clear()
        for n, row in self.row.items():
            self.boxes[n] = load(layout, row)
            for key, v in self.boxes[n].items():
                self.bins[key] += v

    def evaluate(self, proposal, weight):
        nets = sorted({n for k in proposal for n in self.nets[k]})
        changed = {n: self.scorer.row(n) for n in nets}
        delta = 0.0
        for n, row in changed.items():
            if (
                row["cap_ff"] > self.limits["max"]
                or row["max_res_ohm"] > self.limits["ohm"]
                or (n in self.owner and row["cap_ff"] > self.limits["rail_ff"])
            ):
                return
            delta += net_cost(row) - net_cost(self.row[n])
        for t in sorted({self.owner[n] for n in nets if n in self.owner}):
            f = self.pairs[t]
            pair = pair_cost(changed.get(t, self.row[t]), changed.get(f, self.row[f]))
            delta += pair - pair_cost(self.row[t], self.row[f])
        boxes, shifts = {}, defaultdict(float)
        for n, row in changed.items():
            boxes[n] = load(self.layout, row)
            for key, v in boxes[n].items():
                shifts[key] += v
            for key, v in self.boxes[n].items():
                shifts[key] -= v
        density = sum((self.bins[k] + v) ** 6 - self.bins[k] ** 6 for k, v in shifts.items())
        return delta + weight * density, changed, boxes, shifts


def polish_grid(layout):
    """Trade some wire length for fewer overlapping routes in the busiest boxes."""
    sites = Sites(layout)
    costs = GridCosts(layout)
    start = score(layout)
    costs.limits.update(max=start["peak_ff"], ohm=start["max_res_ohm"])
    weight = start["cost"] / max(1.0, sum(v**6 for v in costs.bins.values()))
    order = sorted(layout.instances.keys() - layout.fixed)
    trials = []
    for _ in range(3):
        order.sort(
            key=lambda k: -max((costs.bins[p] for n in costs.nets[k] for p in costs.boxes[n]), default=0.0)
        )
        progress = _sweep(layout, sites, costs, weight, order)
        trials.append(progress)
        if not progress["moves"] + progress["swaps"]:
            break
    layout.place_ports()
    return trials


def choose(layout):
    """Keep the original if crowding persists or estimated wire costs grow too far."""
    before = pressure(layout)
    initial = score(layout)
    result = {"before": before, "initial": initial, "selected": "original"}
    proposal = deepcopy(layout)
    try:
        redistribute(proposal)
    except NoFit as error:
        result["reason"] = str(error)
        return layout, result
    result["sweeps"] = polish_grid(proposal)
    legal(proposal, layout)
    after, candidate = pressure(proposal), score(proposal)
    result.update(after=after, candidate=candidate)
    if after["highest_five_percent_mean"] >= before["highest_five_percent_mean"]:
        result["reason"] = "no reduction in demand for the busiest routing boxes"
    elif (
        candidate["length_um"] > 1.2 * initial["length_um"] or candidate["peak_ff"] > 1.3 * initial["peak_ff"]
    ):
        result["reason"] = "estimated wire length or peak capacitance exceeds the spreading budget"
    else:
        result["selected"] = "spread"
        return proposal, result
    return layout, result
