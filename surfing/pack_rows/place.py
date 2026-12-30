"""Pack a pad-free generated dot around the existing timing chain."""

from math import ceil
from surfing.grouping.place import Rows, _pack, clear_gaps

DX = 460
DY = 5440
MARGIN = 10_000


def floorplan(edge):
    """Return legal whole sites in a square with a 10 µm border, in nm."""
    x0 = ceil(MARGIN / DX) * DX
    y0 = ceil(MARGIN / DY) * DY
    sites = (edge + MARGIN - x0) // DX
    rows = (edge + MARGIN - y0) // DY
    if sites < 1 or rows < 1:
        raise ValueError("core too small for a row")
    return [(str(x0), str(y0+i*DY), ("N", "FS")[i % 2], str(sites), str(DX))
            for i in range(rows)]


def boundary(ports, old, new):
    """Move each port with its edge, preserving its routing layer and track grid."""
    result = {}
    used = set()
    for name, (layer, a, b, c, d) in sorted(ports.items()):
        if layer == "met2" and (b == 0 or d == old):
            x = DX*round((new-old)/(2*DX))
            y = new-old if d == old else 0
            track, pitch, edge = (a+c)//2+x, DX, b == 0
        elif layer == "met3" and (a == 0 or c == old):
            x = new-old if c == old else 0
            y = 680*round((new-old)/1360)
            track, pitch, edge = (b+d)//2+y, 680, a == 0
        else:
            raise ValueError(f"unexpected port edge on {name}")
        if min(a+x, b+y) < 0 or max(c+x, d+y) > new:
            raise ValueError(f"port {name} outside the die")
        if track % pitch != pitch//2 or (layer, edge, track) in used:
            raise ValueError(f"off-grid or overlapping port {name}")
        used.add((layer, edge, track))
        result[name] = layer, a+x, b+y, c+x, d+y
    return result


def compact(layout, edge):
    """Translate the spine intact. Fit each movable cell near its scaled centre."""
    old = layout.rows
    rows = floorplan(edge)
    n, sites = len(rows), int(rows[0][3])
    m, count = len(old), int(old[0][3])
    x0, y0 = map(int, rows[0][:2])
    if n > m or sites > count or old[0][:2] != rows[0][:2]:
        raise ValueError("expected a smaller core on the same grid")
    width = {k: w//DX for k, w in Rows(layout).width.items()}
    if sum(width.values()) > n*sites:
        raise ValueError("cells exceed core capacity")
    pins = {k: len(layout.lef[layout.kind(k)][2]) for k in width}
    target_x, target_y = {}, {}
    occupants = [[] for _ in rows]
    for k, (x, y, _) in layout.instances.items():
        u, v = (x-x0)//DX, (y-y0)//DY
        if k in layout.fixed:
            target_x[k] = u - (count-sites)//2
            # Translate by an even row count so the entire chain retains
            # its orientation and relative pin positions.
            target_y[k] = v - 2*round((m-n)/4)
            if not 0 <= target_y[k] < n:
                raise ValueError("timing chain extends outside the core")
            occupants[target_y[k]].append(k)
        else:
            target_x[k] = round((u+width[k]/2)*sites/count - width[k]/2)
            target_y[k] = v - (m-n)/2

    def fit(keys):
        # _pack pools overlapping intervals and minimizes squared centre
        # displacement for this row order. Reject any shift of the spine.
        if sum(width[k] for k in keys) > sites:
            return None
        keys = sorted(keys, key=lambda k: (2*target_x[k]+width[k], k))
        line = [(target_x[k], width[k], width[k], k in layout.fixed) for k in keys]
        positions = dict(zip(keys, _pack(sites, line), strict=True))
        # A single free site between anchors cannot be filled or moved
        # out of the interval by the final gap legalization pass.
        end = 0
        for k, x in positions.items():
            if k in layout.fixed:
                if x != target_x[k] or x-end == 1:
                    return None
                end = x
            end += width[k]
        if sites-end == 1:
            return None
        cost = sum((x-target_x[k])**2 for k, x in positions.items())
        # Keep room for pin access on the busiest rows.
        cost += 3*max(0, sum(pins[k] for k in keys) - .38*sites)**2
        return cost, positions

    fits = [fit(keys) for keys in occupants]
    if any(row is None for row in fits):
        raise ValueError("timing chain cannot fit the available sites")

    def priority(k):
        # Reserve space for pulse drivers first, then fit wider cells
        # before filling small gaps.
        return (not k.startswith("xp"), -width[k], target_y[k], target_x[k], k)

    for k in sorted(layout.instances.keys()-layout.fixed, key=priority):
        best = None
        for j in sorted(range(n), key=lambda j: abs(j-target_y[k])):
            vertical = ((j-target_y[k])*DY/DX)**2
            if best and vertical > best[0]:
                break
            trial = fit(occupants[j]+[k])
            if trial:
                score = trial[0] - fits[j][0] + vertical
                if not best or score < best[0]:
                    best = score, j, trial
        if not best:
            raise ValueError(f"no legal row for {k}")
        _, j, fits[j] = best
        occupants[j].append(k)

    for j, (_, positions) in enumerate(fits):
        for k, x in positions.items():
            mirror = layout.instances[k][2] in ("FN", "S")
            orient = ("N", "FN", "FS", "S")[2*(j%2)+mirror]
            layout.instances[k] = x0+x*DX, y0+j*DY, orient
    old_die = round(layout.graph["core_um"]*1000) + 2*MARGIN
    layout.ports = boundary(layout.ports, old_die, edge+2*MARGIN)
    layout.rows = rows
    clear_gaps(layout)
    Rows(layout)
    layout.graph.update(compacted=True, core_um=edge/1000)


def crop_tile(layout):
    """Trim mirrored copies as one block while preserving their routing channels."""
    old_die = round(layout.graph["core_um"]*1000) + 2*MARGIN
    x0 = int(layout.rows[0][0])
    rows = Rows(layout)
    cx = layout.pin("clk")[0]
    left = min(x for x, _, _ in layout.instances.values())
    right = max(x+rows.width[k] for k, (x, _, _) in layout.instances.items())
    top = max(y+DY for _, y, _ in layout.instances.values())
    if layout.graph["topology"] != "local_tx2" or left + right != 2*cx:
        raise ValueError("expected a mirror axis through the shared clock")

    # Keep the inter-dot gaps intact. Choose the smallest even width
    # that leaves no one-site gaps at the edges and at least 25% free area.
    occupied = sum(rows.width.values())//DX
    width = max((right-left)//DX, ceil((top-x0)/DX))
    for sites in range(width + width%2, int(layout.rows[0][3])+1, 2):
        edge = x0 + sites*DX - MARGIN
        new_rows = floorplan(edge)
        if 4*occupied > 3*sites*len(new_rows):
            continue
        shift = cx - x0 - sites//2*DX
        if any(line[1][0]-shift-x0 == DX or x0+sites*DX+shift-line[-2][1] == DX
               for line in rows.row.values() if len(line) > 2):
            continue
        break
    else:
        raise ValueError("cannot crop mirrored rows without exceeding the density limit")

    die_delta = edge + 2*MARGIN - old_die
    ports = {}
    for k, (layer, a, b, c, d) in layout.ports.items():
        if k == "clk":
            dx, dy = -shift, 0
        elif layer == "met2" and (b == 0 or d == old_die):
            dx, dy = -shift, die_delta if d == old_die else 0
        elif layer == "met3" and (a == 0 or c == old_die):
            dx, dy = die_delta if c == old_die else 0, 0
        else:
            raise ValueError(f"unexpected tile port {k}")
        if min(a+dx, b+dy) < 0 or max(c+dx, d+dy) > old_die+die_delta:
            raise ValueError(f"tile port {k} outside the die")
        ports[k] = layer, a+dx, b+dy, c+dx, d+dy
    layout.ports = ports
    layout.instances = {k: (x-shift, y, o) for k, (x, y, o) in layout.instances.items()}
    layout.rows = new_rows
    layout.graph["core_um"] = edge/1000
    Rows(layout)
