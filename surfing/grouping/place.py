"""Reduce long data and timing wires on an existing legal placement."""

from bisect import bisect_left
from collections import defaultdict
import json
from pathlib import Path

from .group import Placement, _geometry, hpwl


DATA_WEIGHT = 100
DATA_TARGET_NM = 115_000


class Rows:
    """Track occupied intervals and generate nearby empty sites for a cell."""

    def __init__(self, layout):
        self.row = {}
        self.orient = {}
        self.width = {}
        for left, y, orient, count, step in layout.rows:
            x, y, n, dx = map(int, (left, y, count, step))
            if dx != 460 or x % dx:
                raise ValueError("expected 460 nm site grid")
            self.row[y] = [(x, x), (x+n*dx, x+n*dx)]
            self.orient[y] = orient
        if not self.row:
            raise ValueError("missing placement rows")
        for name in layout.graph["cells"]:
            kind = layout.kind(name)
            width, height, _ = layout.lef[kind]
            if height != 5440 or width % 460:
                raise ValueError(f"off-grid master {kind}")
            self.width[name] = width
            x, y, orient = layout.instances[name]
            if x % 460 or self.orient[y] != ("FS" if orient in ("S", "FS") else "N"):
                raise ValueError(f"off-grid placement of {name}")
            self.add(name, x, y)

    def add(self, name, x, y):
        right = x+self.width[name]
        row = self.row[y]
        idx = bisect_left(row, (x, right))
        if not 0 < idx < len(row) or row[idx-1][1] > x or row[idx][0] < right:
            raise ValueError(f"illegal placement of {name} at {x}, {y}")
        row.insert(idx, (x, right))

    def remove(self, name, x, y):
        self.row[y].remove((x, x+self.width[name]))

    def nearby(self, width, x_target, y_target):
        """Try the nearest site in each of the two gaps flanking the ideal x."""
        x = round(x_target/460)*460
        for y in sorted(self.row, key=lambda r: abs(r-y_target))[:24]:
            row = self.row[y]
            idx = max(1, min(len(row)-1, bisect_left(row, (x, x))))
            for region in (range(idx, 0, -1), range(idx+1, len(row))):
                for j in region:
                    left = row[j-1][1]
                    right = row[j][0]-width
                    if left <= right:
                        yield min(right, max(x, left)), y, self.orient[y]
                        break


def _weight(net):
    if net[0] in "tn":  # Data path
        return DATA_WEIGHT
    if net[0] == "p":
        return 15 if "_l" in net else 25
    if net[0] == "b":
        return 50 if net.split("_")[1].isdigit() else 180
    return 1


def _boxes(layout, name, exclude=None):
    """Bounds of the other pins on each net incident to name."""
    graph = layout.graph
    _, connections = graph["cells"][name]
    width, height, offsets = layout.lef[layout.kind(name)]
    boxes = []
    for pin, wire in connections.items():
        if wire == exclude:
            continue
        other = [layout.pin(k) for k in graph["nets"][wire] if k != name+":"+pin]
        if other:
            x, y = zip(*other)
            dx, dy = offsets[pin]
            boxes.append((_weight(wire), min(x)-dx, max(x)-dx, min(y)-dy, max(y)-dy,
                          width-2*dx, height-2*dy))
    return boxes


def _target(intervals):
    """Minimum of weighted squared distances to interval midpoints."""
    return sum(w*(lo+hi) for w, lo, hi in intervals)//(2*sum(w for w, _, _ in intervals))


def _cost(boxes, x, y, orient, *, shorten=False):
    cost = 0
    for weight, a, b, c, d, flip_x, flip_y in boxes:
        px = x + flip_x if orient in ("FN", "S") else x
        py = y + flip_y if orient in ("FS", "S") else y
        span = max(px, b)-min(px, a) + max(py, d)-min(py, c)
        cost += weight*span**2
        if shorten and weight == DATA_WEIGHT:
            cost += 40*weight*max(0, span-DATA_TARGET_NM)**2
    return cost


def _move(layout, rows, name, *, shorten=False):
    boxes = _boxes(layout, name)
    x = _target([(w, a, b) for w, a, b, _, _, _, _ in boxes])
    y = _target([(w, c, d) for w, _, _, c, d, _, _ in boxes])
    old = layout.instances[name]
    rows.remove(name, *old[:2])
    best, cost = old, _cost(boxes, *old, shorten=shorten)
    sites = rows.nearby(rows.width[name], x, y)
    if shorten:
        # A transmitter can drive four distant pairs. The average target
        # can be far from the best compromise for the two longest wires.
        ox, oy, _ = old
        candidates = set(sites)
        candidates.update(rows.nearby(rows.width[name], ox, oy))
        for w, a, b, c, d, _, _ in boxes:
            if w == DATA_WEIGHT and max(b, ox)-min(a, ox)+max(d, oy)-min(c, oy) > DATA_TARGET_NM:
                candidates.update(rows.nearby(rows.width[name], (a+b)//2, (c+d)//2))
        sites = sorted(candidates)
    for dest in sites:
        value = _cost(boxes, *dest, shorten=shorten)
        if value < cost:
            best, cost = dest, value
    rows.add(name, *best[:2])
    layout.instances[name] = best


def _pair(layout, rows, tap):
    """Place adjacent branch drivers near their common pulse shaper."""
    net = layout.graph["cells"][tap][1]["y"]
    branches = sorted(k.split(":")[0] for k in layout.graph["nets"][net] if k.endswith(":in"))
    if len(branches) != 2 or layout.fixed.intersection(branches):
        raise ValueError(f"expected two movable branches on {net}")
    width = rows.width[branches[0]]
    signals = {}
    for k in branches:
        if rows.width[k] != width or layout.graph["cells"][k][0] != "tree_inv":
            raise ValueError(f"mismatched branches on {net}")
        signals[k] = _boxes(layout, k, exclude=net)
        rows.remove(k, *layout.instances[k][:2])
    x, y = layout.pin(tap+":y")
    _, height, pins = layout.lef["tree_inv"]
    dx, dy = pins["in"]
    candidates = []
    for left, bottom, orient in rows.nearby(2*width, x-width, y-height//2):
        span = (max(x, left+width+dx)-min(x, left+dx)
                + abs(y-bottom-(dy if orient == "N" else height-dy)))
        # A long wire on the shaper distorts the pulse at both branches.
        # Give each pair room to reduce its own loads within a 45 µm span.
        tap_cost = 6*span**2 + 50*max(0, span-45_000)**2
        for a, b in (branches, branches[::-1]):
            cost = (_cost(signals[a], left, bottom, orient)
                    + _cost(signals[b], left+width, bottom, orient))
            candidates.append((tap_cost+cost//25, a, b, left, bottom, orient))
    if not candidates:
        raise ValueError(f"no adjacent branch sites for {tap}")
    _, a, b, left, bottom, orient = min(candidates)
    for k, pos in ((a, left), (b, left+width)):
        rows.add(k, pos, bottom)
        layout.instances[k] = (pos, bottom, orient)


def _pad_only(layout, rows, leaf, capacitor):
    """A dummy leaf has no data sinks, so keep it beside its parent driver."""
    parent = layout.graph["cells"][leaf][1]["in"]
    x, y = layout.pin("x"+parent+":out")
    rows.remove(leaf, *layout.instances[leaf][:2])
    width = rows.width[leaf]
    dx, dy = layout.lef["tree_inv"][2]["in"]
    sites = rows.nearby(width, x-dx, y-dy)
    best = min(sites, key=lambda p: abs(p[0]+dx-x)+abs(p[1]+dy-y))
    rows.add(leaf, *best[:2])
    layout.instances[leaf] = best
    _move(layout, rows, capacitor)


def _shorten_data(layout):
    """Revisit the longest rail pairs first, including their receiving gates."""
    nets = layout.graph["nets"]
    for _ in range(5):
        rows = Rows(layout)
        long_wires = []
        for wire, pins in nets.items():
            if wire[0] in "tn":
                length = hpwl([layout.pin(k) for k in pins])
                if length > DATA_TARGET_NM:
                    long_wires.append((-length, wire))
        if not long_wires:
            break
        visited = set()
        for _, wire in sorted(long_wires):
            for pin in nets[wire]:
                name = pin.split(":")[0]
                if name in visited or name in layout.fixed or name.startswith("xrx"):
                    continue
                if name in layout.instances:
                    _move(layout, rows, name, shorten=True)
                    visited.add(name)
        clear_gaps(layout)


def optimize(layout, *, pair_taps=False, shorten=False):
    """Adjust transmitters, operand fanout and timing cells without moving ports."""
    rows = Rows(layout)
    graph = layout.graph
    data = []
    timing = []
    long_wires = set()
    for wire, pins in graph["nets"].items():
        if wire[0] in "tn":
            x, y = zip(*(layout.pin(k) for k in pins))
            if max(x)-min(x)+max(y)-min(y) > 100_000:
                long_wires.update(pin.split(":")[0] for pin in pins)
    for k, (_, conn) in graph["cells"].items():
        if k in layout.fixed:
            continue
        if "launch" in conn or "fast" in conn:
            leaf = conn.get("fast", conn.get("launch"))
            if int(leaf.split("_")[1]) <= 2 or k in long_wires:
                data.append(k)
        if k.startswith(("xp", "xb", "cpad")):
            timing.append(k)
    for queue in (data, data[::-1], timing, data, timing[::-1]):
        for name in queue:
            _move(layout, rows, name)
    if pair_taps:
        for name, (kind, _) in graph["cells"].items():
            if kind == "surf_tap":
                _pair(layout, rows, name)
        for name in timing[::-1]:
            if name.startswith("cpad") or "_l" in name:
                _move(layout, rows, name)
        for name in timing:
            if name.startswith("cpad"):
                wire = graph["cells"][name][1]["a"]
                if "_l" in wire and len(graph["nets"][wire]) == 2 and "x"+wire not in layout.fixed:
                    _pad_only(layout, rows, "x"+wire, name)
    clear_gaps(layout)
    if shorten:
        _shorten_data(layout)


def clear_gaps(layout):
    """The library has no one-site filler. Leave zero or at least two sites."""
    rows = Rows(layout)
    occupants = defaultdict(list)
    for name, (x, y, _) in layout.instances.items():
        occupants[y].append((x, name))
    for y, cells in occupants.items():
        intervals = rows.row[y]
        if not any(b[0]-a[1] == 460 for a, b in zip(intervals, intervals[1:])):
            continue
        left, right = intervals[0][1], intervals[-1][0]
        cells.sort()
        for radius in (1, 2, 4, 8, 16):
            # For each ending site retain the least total squared movement
            # of the cells up to it. Keep adjacent branch pairs together.
            states = {left: (0, ())}
            previous = ""
            for x, name in cells:
                pair = (name.endswith(("_b0", "_b1")) and name[:-1] == previous[:-1]
                        and x == layout.instances[previous][0]+rows.width[previous])
                next_states = {}
                shifts = (0,) if name in layout.fixed else range(-radius, radius+1)
                for delta in shifts:
                    pos = x+460*delta
                    end = pos+rows.width[name]
                    if end > right:
                        break
                    best = min((cost for p, cost in states.items()
                                if p == pos or not pair and p <= pos-920), default=None)
                    if best:
                        next_states[end] = (best[0]+delta**2, best[1]+(pos,))
                states = next_states
                previous = name
            best = min((v for p, v in states.items() if right-p != 460), default=None)
            if best:
                for (_, name), x in zip(cells, best[1], strict=True):
                    layout.instances[name] = (x, y, layout.instances[name][2])
                break
        else:
            raise ValueError(f"cannot remove one-site gaps on row {y}")


def _pack(count, row):
    """Minimize squared centre movement, keeping cells on the same row in order.

    Each input is (old left, old width, new width, fixed), in sites relative
    to the row start. Removing the cumulative new widths leaves a monotone
    sequence of gaps. Pool adjacent out-of-order means to find that sequence.
    """
    used = 0
    blocks = []
    starts = []
    # A one-unit fixed-cell penalty exceeds the sum of all movable penalties.
    priority = (2*count+1)**3
    for left, old, new, fixed in row:
        weight = priority if fixed else 1
        starts.append(used)
        # Doubled site coordinates keep half-site centre changes exact.
        shift = 2*(left-used)+old-new
        used += new
        total, n = weight*shift, 1
        while blocks and blocks[-1][0]*weight > total*blocks[-1][1]:
            prev, w, size = blocks.pop()
            total += prev
            weight += w
            n += size
        blocks.append((total, weight, n))
    if used > count:
        raise ValueError(f"widened row needs {used} sites, has {count}")
    result = []
    for total, weight, n in blocks:
        gap = min(count-used, max(0, (total+weight)//(2*weight)))
        for _ in range(n):
            result.append(starts[len(result)]+gap)
    return result


def _stretch(graph, taps):
    """Construct the only permitted connectivity change before comparing graphs."""
    cells, nets = graph["cells"], graph["nets"]
    pairs = {}
    for tap in taps:
        if tap in pairs or tap not in cells or cells[tap][0] != "surf_tap":
            raise ValueError(f"invalid stretch tap {tap}")
        first, second = "xdelay1_"+tap, "xdelay2_"+tap
        mid, end = tap+"_mid", tap+"_end"
        if first in cells or second in cells or mid in nets or end in nets:
            raise ValueError(f"duplicate delay path at {tap}")
        stop = cells[tap][1]["b"]
        cells[tap][1]["b"] = end
        cells[first] = ["inv", {"in": stop, "out": mid}]
        cells[second] = ["inv", {"in": mid, "out": end}]
        nets[stop][first+":in"] = nets[stop].pop(tap+":b")
        nets[mid] = {first+":out": "output", second+":in": "input"}
        nets[end] = {second+":out": "output", tap+":b": "input"}
        pairs[tap] = (first, second)
    return pairs


def _fit_rows(layout, old, by_row, extra):
    """Treat each shaper and its optional delay pair as a single master."""
    for y, occupants in by_row.items():
        left, right = old.row[y][0][1], old.row[y][-1][0]
        occupants.sort()
        row = []
        for x, k in occupants:
            before, after = extra.get(k, (0, 0))
            width = layout.lef[layout.kind(k)][0]//460
            row.append(((x-left)//460-before, old.width[k]//460+before+after,
                        width+before+after, k in layout.fixed))
        for (_, k), site in zip(occupants, _pack((right-left)//460, row), strict=True):
            before, _ = extra.get(k, (0, 0))
            layout.instances[k] = (left + (site+before)*460, y, layout.instances[k][2])


def _place_pairs(layout, pairs, extra):
    facing = {"N": "FN", "FN": "N", "FS": "S", "S": "FS"}
    for tap, (first, second) in pairs.items():
        x, y, orient = layout.instances[tap]
        if extra[tap][0]:
            start, stop = x-3680, x-1840
        else:
            stop = x+layout.lef[layout.kind(tap)][0]
            start = stop+1840
        layout.instances[first] = (start, y, facing[orient])
        layout.instances[second] = (stop, y, facing[orient])


def _keep_anchors(layout, old, by_row, extra):
    """Move one data gate out of a crowded interval between two fixed spines."""
    rows = Rows(layout)
    shifted = {y for y, row in by_row.items()
               if any(k in layout.fixed and x != layout.instances[k][0] for x, k in row)}
    retry = {}
    for y in sorted(shifted):
        row = by_row[y]
        anchors = [i for i, (_, k) in enumerate(row) if k in layout.fixed]
        for left, right in zip(anchors, anchors[1:]):
            x1, a = row[left]
            x2, b = row[right]
            room = x2-x1-rows.width[a]-460*(extra.get(a, (0, 0))[1]+extra.get(b, (0, 0))[0])
            between = row[left+1:right]
            excess = sum(rows.width[k] for _, k in between)-room
            if excess <= 0:
                continue
            options = []
            for x, k in between:
                width = rows.width[k]
                if width < excess or "fast" not in layout.graph["cells"][k][1]:
                    continue
                for site in rows.nearby(width, x, y):
                    nx, ny, _ = site
                    if ny not in shifted:
                        options.append((abs(x-nx)+abs(y-ny), width, k, site))
            if options:
                _, _, k, site = min(options)
                rows.add(k, *site[:2])
                layout.instances[k] = site
                retry[y] = [(x, name) for x, name in row if layout.instances[name][1] == y]
    _fit_rows(layout, old, retry, extra)


def widen_tcl(source, target):
    """Fit replacement masters and optional stop delays on the seed rows."""
    layout = Placement(source)
    old = Rows(layout)
    target = Path(target)
    graph = json.loads((target/"graph.json").read_text())
    pairs = _stretch(layout.graph, graph.get("stretch_taps", ()))
    if any(layout.graph[key] != graph[key] for key in ("cells", "nets", "ports", "branches")):
        raise ValueError("resizing changed connectivity")
    layout.graph = graph
    layout.lef = _geometry((target/"cells.lef").read_text())
    extra = {}
    for tap, pair in pairs.items():
        if any(layout.lef[layout.kind(k)][:2] != (1840, 5440) for k in pair):
            raise ValueError(f"expected four-site delay inverters at {tap}")
        # Mirrored spines have free space on the left of each shaper.
        extra[tap] = (8, 0) if layout.instances[tap][2] in ("FN", "S") else (0, 8)
    by_row = defaultdict(list)
    for k, (x, y, _) in layout.instances.items():
        by_row[y].append((x, k))
    _fit_rows(layout, old, by_row, extra)
    temporary = set()
    if pairs:
        _place_pairs(layout, pairs, extra)
        _keep_anchors(layout, old, by_row, extra)
        _place_pairs(layout, pairs, extra)
        for tap, (first, second) in pairs.items():
            if tap not in layout.fixed:
                temporary.update((tap, first, second))
            layout.fixed.update((tap, first, second))
    clear_gaps(layout)
    layout.fixed.difference_update(temporary)
    return layout.tcl()
