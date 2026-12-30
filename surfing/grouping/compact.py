"""Place leaf drivers and regroup same-tap loads on a compact pulse tree."""

from bisect import bisect_left
from collections import defaultdict
from itertools import combinations

from surfing.wires.build import connectivity

from .compare import apply
from .group import hpwl, rewire
from .place import Rows, clear_gaps


# A pruned leaf still loads its parent by 25 µm of nominal met4 (3.70 fF).
# On the compact short route that is about 16 µm of routed branch wire.
PAD_LENGTH = 16_000


def _aliases(graph):
    """Group the sorted logical aliases by physical leaf and load type."""
    aliases = defaultdict(list)
    for wire, (leaf, pin) in sorted(graph["branches"].items()):
        if wire.startswith("f"):
            role = pin.rsplit(":", 1)[1]
            if role not in ("launch", "fast"):
                raise ValueError(f"unexpected load {pin}")
            aliases[leaf, role].append(wire)
    return aliases


def reapply(deck, graph):
    """Replay the leaves of a routed graph on a deck with other stimulus timing."""
    original = connectivity(deck)
    before, after = _aliases(original), _aliases(graph)
    if before.keys() != after.keys():
        raise ValueError("different timing leaves")
    mapping = {}
    for (leaf, role), pins in before.items():
        new = after[leaf, role]
        if len(new) != len(pins):
            raise ValueError(f"fanout changed on {leaf}")
        for old, wire in zip(pins, new, strict=True):
            src = original["branches"][wire][0]
            if src.rsplit("_", 1)[0] != leaf.rsplit("_", 1)[0]:
                raise ValueError(f"{wire} changed spine or level")
            mapping[old] = wire
    result = rewire(deck, mapping)
    physical = connectivity(result)
    for key in ("cells", "nets", "ports", "branches"):
        if physical[key] != graph[key]:
            raise ValueError(f"different physical {key}")
    return result


def _box(points):
    x, y = zip(*points)
    return min(x), max(x), min(y), max(y)


def _center(box):
    a, b, c, d = box
    return (a+b)//2, (c+d)//2


def _span(box, point):
    a, b, c, d = box
    x, y = point
    return max(b, x)-min(a, x)+max(d, y)-min(c, y)


def _seed(pins, sizes, loc, axis):
    """Partition along successive long axes without splitting a load slot."""
    if len(sizes) == 1:
        return [pins]
    n = len(sizes)//2
    cut = sum(sizes[:n])
    if axis is None:
        a, b, c, d = _box([loc[k] for k in pins])
        axis = 0 if b-a > d-c else 1
    p = sorted(pins, key=lambda k: (loc[k][axis], loc[k][1-axis], k))
    return _seed(p[:cut], sizes[:n], loc, None)+_seed(p[cut:], sizes[n:], loc, None)


def _clusters(aliases, loc):
    """Exchange pairs until no individual swap decreases the two cluster spans."""
    leaves = sorted(aliases)
    sizes = [len(aliases[k]) for k in leaves]
    pins = [k for leaf in leaves for k in aliases[leaf]]

    def quality(group):
        pts = [loc[k] for k in group]
        x, y = zip(*pts)
        span = max(x)-min(x)+max(y)-min(y)
        return span*(span+50000)

    candidates = []
    for axis, sign in ((0, 1), (1, 1), (0, -1), (1, -1)):
        groups = _seed(pins, sizes[::sign], loc, axis)[::sign]
        candidates.append((sum(map(quality, groups)), groups))
    _, groups = min(candidates)
    costs = [quality(g) for g in groups]
    changed = True
    while changed:
        changed = False
        for i, j in combinations(range(len(groups)), 2):
            a, b = groups[i], groups[j]
            for m, u in enumerate(a):
                for n, v in enumerate(b):
                    a[m], b[n] = v, a[m]
                    ca, cb = quality(a), quality(b)
                    if ca+cb < costs[i]+costs[j]:
                        costs[i], costs[j] = ca, cb
                        changed = True
                    else:
                        a[m], b[n] = b[n], a[m]
    return groups


def _balance(layout, groups, leaves, loc):
    """Assign whole equal-size clusters to the two branch inverters."""
    if len(groups) <= 4:
        return groups
    drivers = [layout.graph["cells"]["x"+k][1]["in"] for k in leaves]
    roots = [layout.pin("x"+drivers[j]+":out") for j in (0, 4)]
    centers = [_center(_box([loc[p] for p in g])) for g in groups]
    partial = int(len(groups[-1]) < len(groups[0]))
    choices = []
    for first in combinations(range(len(groups)-partial), 4):
        second = tuple(i for i in range(len(groups)) if i not in first)
        cost = 0
        for root, side in zip(roots, (first, second), strict=True):
            span = hpwl([root]+[centers[i] for i in side])+(4-len(side))*PAD_LENGTH
            cost += span*span
        choices.append((cost, first+second))
    return [groups[i] for i in min(choices)[1]]


def _mapping(layout):
    taps = defaultdict(dict)
    loc = {}
    for (leaf, role), pins in _aliases(layout.graph).items():
        taps[leaf.rsplit("_", 1)[0], role][leaf] = pins
        for pin in pins:
            loc[pin] = layout.pin(layout.graph["branches"][pin][1])
    mapping = {}
    for aliases in taps.values():
        leaves = sorted(aliases)
        groups = _balance(layout, _clusters(aliases, loc), leaves, loc)
        for k, pins in zip(leaves, groups, strict=True):
            mapping.update(zip(aliases[k], sorted(pins), strict=True))
    return mapping


def _sites(rows, width, target):
    """Keep a zero or two-site minimum gap on each side of the new cell."""
    for x, y, orient in rows.nearby(width, *target):
        intervals = rows.row[y]
        i = bisect_left(intervals, (x, x+width))
        left = intervals[i-1][1]
        right = intervals[i][0]-width
        if x-left != 460 and right-x != 460:
            yield x, y, orient
        elif right-left != 460:
            if x-left == 460:
                yield left, y, orient
            if right-x == 460:
                yield right, y, orient


def _pad(layout, rows, cell):
    net = layout.graph["cells"][cell][1]["a"]
    name = "x"+net
    x, y = layout.pin(name+":out")
    dx, dy = layout.lef[layout.kind(cell)][2]["a"]
    rows.remove(cell, *layout.instances[cell][:2])
    site = min(_sites(rows, rows.width[cell], (x-dx, y-dy)),
               key=lambda p: abs(p[0]+dx-x)+abs(p[1]+dy-y), default=layout.instances[cell])
    rows.add(cell, *site[:2])
    layout.instances[cell] = site


def _move_leaf(layout, rows, leaf):
    net = layout.graph["nets"]
    cell = "x"+leaf
    branch = layout.graph["cells"][cell][1]["in"]
    bx, by = layout.pin("x"+branch+":out")
    inputs = [layout.pin(k) for k in net[branch] if k != cell+":in"]
    loads = [layout.pin(k) for k in net[leaf] if k.endswith((":launch", ":fast"))]
    destinations = _box(loads)
    source = _box(inputs)
    sx, sy = _center(source)
    dx, dy = _center(destinations)
    missing = 4-sum(k.endswith(":in") for k in net[branch])
    width, height, pins = layout.lef[layout.kind(cell)]
    old = layout.instances[cell]
    rows.remove(cell, *old[:2])
    options = {old}
    for x, y in ((dx, dy), ((dx+sx)//2, (dy+sy)//2), (sx, sy)):
        options.update(_sites(rows, width, (x-width//2, y-height//2)))

    def cost(site):
        x, y, orient = site
        flip_y = orient in ("FS", "S")
        flip_x = orient in ("FN", "S")
        ix, iy = pins["in"]
        ox, oy = pins["out"]
        inn = (x+(width-ix if flip_x else ix), y+(height-iy if flip_y else iy))
        out = (x+(width-ox if flip_x else ox), y+(height-oy if flip_y else oy))
        bs = _span(source, inn) + missing*PAD_LENGTH
        ls = _span(destinations, out)
        distance = abs(out[0]-dx)+abs(out[1]-dy)
        # If a sibling defines the bounding box, inward moves can leave its
        # span unchanged. The radial term lets several siblings move together.
        radial = abs(bx-inn[0])+abs(by-inn[1])
        cost = 10*ls**2 + 19*bs**2 + 2*distance**2 + 2*radial**2
        cost += 150*max(0, bs-80_000)**2 + 90*max(0, ls-85_000)**2
        return cost, site != old, site

    best = min(options, key=cost)
    rows.add(cell, *best[:2])
    layout.instances[cell] = best


def timing(deck, layout):
    """Regroup equivalent pins and move leaf drivers in place. Return the revised deck."""
    graph = layout.graph
    original = connectivity(deck)
    for key in ("cells", "nets", "ports", "branches"):
        if original[key] != graph[key]:
            raise ValueError(f"mismatched placement {key}")
    rows = Rows(layout)
    apply(layout, _mapping(layout))
    leaves = sorted(k for k, role in _aliases(graph))
    pads = [k for k in sorted(graph["cells"]) if k.startswith("cpadp") and "_l" in k
            and k not in layout.fixed]
    for order in (leaves, leaves[::-1], leaves):
        for k in pads:
            _pad(layout, rows, k)
        for leaf in order:
            if "x"+leaf not in layout.fixed:
                _move_leaf(layout, rows, leaf)
    for k in pads:
        _pad(layout, rows, k)
    clear_gaps(layout)
    Rows(layout)
    return reapply(deck, graph)
