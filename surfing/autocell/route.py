"""Route M1 terminals and choose accessible M2 pins on a SKY130A double row."""

from collections import Counter, defaultdict
from heapq import heapify, heappop, heappush
from math import inf

PITCH = 460
HEIGHT = 5440
# M3 tracks for pin access, plus two escape tracks beside the supply strips.
# Shift the two tracks below gate contacts so even a via (half-length
# 160 nm) clears a neighbouring M1 contact pad (half-length 145 nm)
# by 140 nm. Extend M2 to the exact M3 access grid at the pin.
ACCESS = dict(zip((1020, 1690, 2290, 3060, 3740, 4420), range(1020, 4421, 680)))
TRACKS = (540, *ACCESS, 4900)
RAILS = {"vss": 0, "vdd": HEIGHT}


def _grid(cell, terminals):
    """Reserve each contact and its M1 connection to the nearest track."""
    xs = range(PITCH//2, cell.width, PITCH)
    reserved, pads = {}, []
    contacts = defaultdict(list)
    metal = {(x0, y0, x1, y1) for layer, x0, y0, x1, y1 in cell.rects
             if layer == "m1" and y1 > 170 and y0 < HEIGHT-170}
    for name, points in terminals.items():
        if not points:
            raise ValueError(f"{name} has no contacts")
        for x, y in points:
            if x not in xs or y % 5 or min(y, HEIGHT-y) < 525:
                raise ValueError(f"{name} terminal {(x, y)} outside routing grid")
            box = x-145, y-145, x+145, y+145
            if box not in metal:
                raise ValueError(f"{name} terminal {(x, y)} missing or reused")
            metal.remove(box)
            if any(abs(other-y) < 430 for other in contacts[x]):
                raise ValueError(f"{name} terminal {(x, y)} too close to another M1 pad")
            contacts[x].append(y)
            track = min(TRACKS, key=lambda t: abs(t-y))
            if (1, x, track) in reserved:
                raise ValueError(f"Multiple terminals at x={x} on track {track}")
            reserved[1, x, track] = name
            if track != y:
                pads.append((x, y, track))
            if any(t != track and abs(t-y) < 445 for t in TRACKS):
                raise ValueError(f"{name} terminal {(x, y)} blocks adjacent track")
    if metal:
        raise ValueError(f"Unassigned M1 obstacles {sorted(metal)}")

    edges = defaultdict(list)

    def link(a, b, cost):
        edges[a].append((b, cost))
        edges[b].append((a, cost))

    # Charge the physical length in nm on preferred directions (vertical
    # M1, horizontal M2), twice that elsewhere and 850 per layer change.
    for x in xs:
        for y in TRACKS:
            link((1, x, y), (2, x, y), 850)
            if x != xs[0]:
                for layer in (1, 2):
                    link((layer, x-PITCH, y), (layer, x, y), PITCH*(2 if layer == 1 else 1))
        for lo, hi in zip(TRACKS, TRACKS[1:]):
            for layer in (1, 2):
                link((layer, x, lo), (layer, x, hi), (hi-lo)*layer)
        for name, y in RAILS.items():
            if name in terminals:
                reserved[1, x, y] = name
                link((1, x, y), (1, x, TRACKS[-1] if y else TRACKS[0]), 540)
    access = {(2, x, y) for x in xs[1:-1] for y in ACCESS}
    return edges, reserved, pads, access


def _extend(graph, tree, goals, blocked, penalty):
    """Find a least-cost branch from any point of the existing tree."""
    reached = dict.fromkeys(tree)
    costs = dict.fromkeys(tree, 0)
    queue = [(0, node) for node in tree]
    heapify(queue)
    while queue:
        distance, node = heappop(queue)
        if distance != costs[node]:
            continue
        if node in goals:
            branch = [node]
            while reached[node] is not None:
                node = reached[node]
                branch.append(node)
            return branch
        for nxt, cost in graph[node]:
            if nxt in blocked:
                continue
            total = distance + cost + penalty.get(nxt, 0)
            if total < costs.get(nxt, inf):
                reached[nxt], costs[nxt] = node, total
                heappush(queue, (total, nxt))
    return []


def _plan(graph, reserved, access, order, ports, history, overlap_cost):
    used, wires, pins = Counter(), [], {}
    penalty = history.copy()
    for name in order:
        terminals = {node for node, owner in reserved.items() if owner == name}
        tree = ({node for node in terminals if node[2] == RAILS[name]}
                if name in RAILS else {min(terminals)})
        pending = terminals - tree
        blocked = reserved.keys() - terminals
        while pending or (name in ports and name not in pins):
            branch = _extend(graph, tree, pending or access, blocked, penalty)
            if not branch:
                raise ValueError(f"Cannot reach {name} on the routing grid")
            if pending:
                pending.remove(branch[0])
            else:
                _, x, y = branch[0]
                pins[name] = x, y
                # Simultaneous M3 via fixtures occupy 740 x 330 nm each.
                # Adjacent rows have 350 nm of space. On the same row leave
                # at least 300 nm between the two landing rectangles.
                access = {p for p in access if p[2] != y or abs(p[1]-x) >= 1040}
            tree.update(branch)
            wires.extend(zip(branch, branch[1:]))
        used.update(tree)
        for node in tree:
            penalty[node] += overlap_cost
    conflicts = {node for node, count in used.items() if count > 1}
    return wires, pins, conflicts


def _draw(cell, pads, wires, pins):
    lengths = {1: sum(abs(y-track) for x, y, track in pads),
               2: sum(abs(y-ACCESS[y]) for x, y in pins.values())}
    vias = 0
    for x, y, track in pads:
        cell.wire("m1", x, y, x, track, 145)
    runs = defaultdict(list)
    for (layer, x, y), (other, u, v) in wires:
        if other != layer:
            cell.via(x, y)
            vias += 1
        elif x == u:
            runs[layer, True, x].append(sorted((y, v)))
        else:
            runs[layer, False, y].append(sorted((x, u)))
    for (layer, vertical, fixed), spans in runs.items():
        merged = []
        for lo, hi in sorted(spans):
            if merged and merged[-1][1] == lo:
                merged[-1][1] = hi
            else:
                merged.append([lo, hi])
        for lo, hi in merged:
            lengths[layer] += hi-lo
            if vertical:
                cell.wire(f"m{layer}", fixed, lo, fixed, hi)
            else:
                cell.wire(f"m{layer}", lo, fixed, hi, fixed)
    for name, (x, y) in pins.items():
        if y != ACCESS[y]:
            cell.wire("m2", x, y, x, ACCESS[y], 130)
        cell.pin(name, x, ACCESS[y])
    return dict(m1_nm=lengths[1], m2_nm=lengths[2], via_count=vias)


def route(cell, terminals, ports):
    """Wire all named M1 contact centres (nm) in place, with one M2 pin per port.

    Pass only signal ports. A vdd or vss terminal connects to the matching
    rail. Failed searches leave the cell unchanged. Report search passes,
    via count and summed segment lengths, including contact and pin stubs.
    """
    if cell.offset or cell.width % PITCH or any(l in ("m2", "v1", "m3") for l, *_ in cell.rects):
        raise ValueError("Expected an unrouted cell on the 460 nm site grid")
    if len(set(ports)) != len(ports) or not set(ports) <= terminals.keys() - cell.labels.keys():
        raise ValueError("Each port must name a distinct signal with terminals")
    graph, reserved, pads, access = _grid(cell, terminals)
    order = sorted(terminals, key=lambda net: (-len(terminals[net]), net))
    # First avoid occupied tracks. If the sequential search would block
    # a net, allow a temporary overlap and raise its cost on every retry.
    # Terminal reservations stay fixed. Paint only a disjoint solution.
    history = Counter()
    for attempt in range(64):
        if attempt == 32:
            # When fanout ordering stalls, give long crossings first
            # choice of horizontal tracks and negotiate again.
            spans = {n: max(x for x, _ in pts) - min(x for x, _ in pts)
                     for n, pts in terminals.items()}
            order = sorted(terminals, key=lambda net: (-spans[net], net))
            history.clear()
        cost = inf if attempt == 0 else 1500 + 500 * (attempt % 32)
        try:
            wires, pins, conflicts = _plan(graph, reserved, access, order, ports, history, cost)
        except ValueError:
            if attempt == 0:
                continue
            raise
        if not conflicts:
            return _draw(cell, pads, wires, pins) | dict(passes=attempt+1)
        for node in conflicts:
            history[node] += 2500
    raise ValueError(f"Cannot route {cell.name}, conflicting layer and nm coordinates {sorted(conflicts)}")
