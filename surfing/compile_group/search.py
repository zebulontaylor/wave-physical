"""Reassign a level's assist pins while keeping the entire inverter tree in place."""

from collections import defaultdict
from functools import lru_cache
from itertools import product
import re

from surfing.compile_rc import estimate_net
from surfing.compile_rc.model import _row, SCALES
from surfing.tree.tree import PAD_FF

LEAF = re.compile(r"p(\d+)_(\d+)_l\d+")


def inventory(graph):
    """Check the eight-slot limit and return each leaf’s aliases and sink pins."""
    groups = {k: [] for k in graph["nets"] if LEAF.fullmatch(k)}
    pins, seen = {}, set()
    for name, (src, pin) in graph["branches"].items():
        if re.fullmatch(r"f\d+", name):
            if src not in groups or pin in seen:
                raise ValueError(f"invalid pulse alias {name}")
            groups[src].append(name)
            pins[name] = pin
            seen.add(pin)
    if not groups:
        raise ValueError("missing pulse tree")
    for leaf, aliases in groups.items():
        tx = level(leaf) == 0
        role = "launch" if tx else "fast"
        sinks = {p for p, r in graph["nets"][leaf].items() if r == "input"}
        if (not 0 < len(aliases) <= (4 if tx else 8)
                or sinks != {pins[a] for a in aliases}
                or any(p.split(":")[1] != role for p in sinks)):
            raise ValueError(f"invalid load bank on {leaf}")
    return {n: tuple(sorted(g)) for n, g in sorted(groups.items())}, pins


def level(leaf):
    return int(LEAF.fullmatch(leaf)[2])


def bank(leaf, cross_spines):
    return level(leaf) if cross_spines else leaf.rsplit("_", 1)[0]


def exchanges(a, b, tx):
    """Move one load to a free slot or exchange two occupied slots."""
    for i, j in product(range(len(a)), range(len(b))):
        yield tuple(sorted(a[:i] + a[i+1:] + (b[j],))), tuple(sorted(b[:j] + b[j+1:] + (a[i],)))
    if tx:
        return
    if len(a) > 1 and len(b) < 8:
        for i, pin in enumerate(a):
            yield a[:i] + a[i+1:], tuple(sorted(b + (pin,)))
    if len(b) > 1 and len(a) < 8:
        for i, pin in enumerate(b):
            yield tuple(sorted(a + (pin,))), b[:i] + b[i+1:]


def _pairs(group, positions):
    """Compare adjacent strips. At most eight leaves fit on each tap."""
    ordered = sorted(group, key=lambda k: (positions[k], k))
    for i, a in enumerate(ordered):
        for b in ordered[i+1:i+9]:
            yield a, b


def assign(layout, measured, cross_spines):
    """Minimize the estimated load tail. Feedback weights stay fixed for the search."""
    groups, pins = inventory(layout.graph)
    taps = defaultdict(list)
    for leaf in groups:
        taps[bank(leaf, cross_spines)].append(leaf)
    positions = {n: layout.pin(f"x{n}:out") for n in groups}
    before = {n: estimate_net(layout, n)["cap_ff"] for n in groups}
    # A measured detour need not recur after routing. Bound its influence
    # on the cost and keep the unweighted model for all acceptance checks.
    weights = {n: max(1., min(2., measured[n]["cap_ff"] / c)) for n, c in before.items()}

    parents = {n: layout.graph["cells"]["x"+n][1]["in"] for n in groups}
    original = {k: parents[n] for n, loads in groups.items() for k in loads}
    # Penalize sending an additional assist to an already heavily loaded
    # parent. These weights reflect the original route, not a new extraction.
    excess = {p: max(0., measured[p]["cap_ff"] - SCALES["branch"]) for p in set(parents.values())}

    @lru_cache(maxsize=8192)
    def cost(leaf, loads):
        row = _row(layout, {"driver": f"x{leaf}:out", "sinks": [pins[a] for a in loads], "class": "leaf"})
        c = row["cap_ff"]
        load = c + PAD_FF * len(loads) * (1 if level(leaf) else 2)
        p = parents[leaf]
        penalty = sum(max(0., excess[p] - excess[original[k]])**2 for k in loads)
        return c, load, weights[leaf] * load**2 + penalty

    def objective(a, b, left, right):
        x, y = cost(a, left), cost(b, right)
        return x[2]+y[2], max(x[1], y[1]), max(x[0], y[0]), x[0]+y[0]

    for group in taps.values():
        for _ in range(4):
            moved = False
            pairs = sorted(_pairs(group, positions),
                           key=lambda p: (-max(weights[n]*cost(n, groups[n])[1] for n in p), p))
            for a, b in pairs:
                left, right = groups[a], groups[b]
                old = best = objective(a, b, left, right)
                for l, r in exchanges(left, right, level(a) == 0):
                    trial = objective(a, b, l, r)
                    if trial[0] < best[0] and all(t <= o for t, o in zip(trial[1:], old[1:])):
                        best = trial
                        groups[a], groups[b] = l, r
                        moved = True
            if not moved:
                break
    return {alias: leaf for leaf, loads in groups.items() for alias in loads}
