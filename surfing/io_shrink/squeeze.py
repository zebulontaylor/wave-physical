"""Generate compact I/O and timing cells from the existing narrow schematics."""

from dataclasses import replace
from itertools import product
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "cell_shrink"))
import fold
from fold import Cell, BODY, HEIGHT, PITCH, route
from place import _orders, _flatten, _read, Placement

START = 850
# The exposed source or drain needs 215 nm to the cut centre and 135 nm
# to the active edge. Keep another 180 nm for well enclosure on the PMOS.
MARGIN = 530
MASTERS = (
    "surf_tx2",
    "surf_rx",
    "surf_tap_240",
    "inv_240",
    "inv_230",
    "inv_055",
    "inv_070",
    "inv_080",
    "inv_095",
    "inv_115",
)


class Tapped(Cell):
    """Butt a tap against the full height of its own rail's source diffusion."""

    def bodies(self, rows):
        self.first = {k: row[0].x - fold.REACH for k, row in rows.items()}
        for kind, active, rail in (("p", "n", 0), ("n", "p", HEIGHT)):
            w = rows[active][0].device.width
            sign = -1 if rail else 1
            a = rail + sign * 360
            b = a + sign * w
            # Short NMOS sources leave room for just one cut. Move their
            # substrate tap left so the two neighbouring cuts clear each other.
            tx = 280 if w < 700 else 305
            right = tx + 165
            self.rect(kind + "sd", tx - 125, min(a, b), right, max(a, b))
            self.pad(kind + "sc", tx, a + sign * 205)
            lo, hi = sorted((rail, a + sign * 285))
            self.rect("li", tx - 85, lo - 85, self.first[active] + 85, hi + 85)
            self.contact(325, rail)
            self.rect(active + "diff", right, min(a, b), self.first[active], max(a, b))

    def diffusion(self, kind, x, width, supply):
        if x != self.first[kind]:
            at = len(self.rects)
            super().diffusion(kind, x, width, supply)
            if self.width - x < 325:
                layer, l, b, r, t = self.rects[at]
                self.rects[at] = (layer, l, b, r - 10, t)
            return
        if not supply:
            raise ValueError("Butted body contact requires a supply diffusion")
        edge = fold.ACTIVE_Y[kind]
        sign = 1 if kind == "n" else -1
        # The wider devices use vertical separation from the tap instead.
        first = 160 if width < 700 else 545
        end = 0 if kind == "n" else HEIGHT
        for dy in range(first, width - 125 + 1, 360):
            self.pad(kind + "dc", x, edge + dy * sign)
        self.wire("li", x, end, x, edge + (dy + 80) * sign)


def draw(pair, width, butt=False):
    rows = pair.rows
    tall = max(p.device.width for p in rows["p"])
    well = min(2660, 5080 - tall - 180)
    if butt:
        cell = Tapped(pair.name, width, well=well)
        cell.bodies(rows)
    else:
        cell = Cell(pair.name, width, well=well)
        cell.tap(fold.TAP)
    ports = tuple(net for net in pair.ports if net not in BODY.values())
    gates = []
    contacts = []
    shared = {(p.x, p.device.g) for p in rows["n"]} & {(p.x, p.device.g) for p in rows["p"]}
    for row, devices in rows.items():
        edge, y = fold.ACTIVE_Y[row], fold.GATE_Y[row]
        for p, a, b, right in fold.coordinates(devices):
            dev = p.device
            inner = edge - dev.width if row == "p" else edge + dev.width
            cell.rect(dev.kind + "diff", a, min(edge, inner), b, max(edge, inner))
            common = (p.x, dev.g) in shared
            if not common or row == "n":
                if row == "p" and dev.width > 2000:
                    raise ValueError("Unaligned full-height PMOS")
                cell.gate(p.x, min(y, edge), HEIGHT - 360 if common else max(y, edge))
                if gates and gates[-1][2] == dev.g and gates[-1][1] == y and p.x - gates[-1][0] < 480:
                    cell.rect("poly", gates[-1][0], y - 165, p.x + 75, y + 165)
                else:
                    cell.pad("poly", p.x, y, 135, 165)
                    cell.pad("pc", p.x, y)
                    gates.append((p.x, y, dev.g))
            if not p.share_left:
                contacts.append((row, a, dev.width, p.left))
            w = min(dev.width, right.device.width) if right else dev.width
            contacts.append((row, b, w, p.right))
    return cell, fold.terminals(cell, rows, contacts, gates, ports), ports


def fingers(dev):
    """Allow a 2.5 µm PMOS finger when a common gate reaches the opposite row."""
    limit = 1500 if dev.kind == "n" else 2500
    count = (dev.width - 1) // limit + 1
    if dev.width % (count * 5):
        raise ValueError("Nonuniform fingers")
    return [replace(dev, width=dev.width // count)] * count


def align(n, p, butt):
    """Stretch gaps to align tall PMOS fingers with their NMOS gate contacts."""
    up = [i for i, d in enumerate(p) if d.device.width > 2000]
    labels = [p[i].device.g for i in up]
    lo = [i for i, d in enumerate(n) if d.device.g in labels]
    if labels != [n[i].device.g for i in lo]:
        return
    for i, j in zip(lo, up):
        dx = p[j].x - n[i].x
        if butt and ((i == 0 and dx > 0) or (j == 0 and dx < 0)):
            return
        if dx > 0:
            n = n[:i] + [replace(d, x=d.x + dx) for d in n[i:]]
        elif dx < 0:
            p = p[:j] + [replace(d, x=d.x - dx) for d in p[j:]]
    return n, p


def pairs(devices, butt):
    orders = {}
    start = START if butt else fold.LEFT
    for kind in BODY:
        fs = [f for dev in devices if dev.kind == kind for f in fingers(dev)]
        trails = _orders(fs, 480, 1150)
        expanded = list(trails)
        for row in trails:
            if row[0].left == row[-1].right:
                expanded.extend(row[i:] + row[:i] for i in range(1, len(row)))
        # Rotate complete strips too, keeping their shared diffusion intact.
        if any(q.width > 2000 for q in devices) and len(devices) > 2:
            for row in trails:
                if row[0].left != row[-1].right:
                    expanded.extend(
                        row[i:] + row[:i] for i in range(1, len(row)) if not row[i].share_left
                    )
        orders[kind] = []
        for row in expanded:
            if butt and row[0].left != BODY[kind]:
                continue
            packed = fold.pack(row, start)
            # Adjacent fingers of one device can use a single poly contact.
            if (
                butt
                and len(packed) >= 2
                and packed[0].device.g == packed[1].device.g
                and packed[0].device.width == packed[1].device.width
                and packed[1].share_left
            ):
                packed[1] = replace(packed[1], x=start + 430)
            orders[kind].append(packed)
    ranks = []
    for n, p in product(orders["n"], orders["p"]):
        matched = align(n, p, butt)
        if not matched:
            continue
        n, p = matched
        nkeys = {(q.x, q.device.g) for q in n}
        tall = {(q.x, q.device.g) for q in p if q.device.width > 2000}
        if not tall <= nkeys:
            continue
        shared = len(nkeys & {(q.x, q.device.g) for q in p})
        rows = dict(n=n, p=p)
        width = (max(n[-1].x, p[-1].x) + MARGIN + PITCH - 1 + 10 * (not butt)) // PITCH * PITCH
        ranks.append((width, fold.span(rows) - 960 * shared, rows))
    return sorted(ranks, key=lambda r: r[:2])


def synthesize(path, name):
    """Search up to 120 ranked row pairs and 17 distinct metal assignments."""
    if name not in MASTERS:
        raise ValueError(f"No control template for {name}")
    butt = name not in ("surf_tx2", "surf_rx")

    ports, devices = _flatten(_read([path]), name, {})
    ranks = pairs(devices, butt)
    seen = set()
    error = "No candidates"
    for width, _, rows in ranks[:120]:
        slack = width - MARGIN - 10 * (not butt) - max(r[-1].x for r in rows.values())
        for dx in range(0, slack + 1, 10):
            # A butted source fixes the first inverter pair at the cell edge.
            shifted = {
                k: [replace(q, x=q.x + (dx if not butt or i >= 2 else 0)) for i, q in enumerate(row)]
                for k, row in rows.items()
            }
            pair = Placement(name, ports, devices, shifted)
            try:
                cell, pts, signals = draw(pair, width, butt)
                key = width, tuple((k, tuple(v)) for k, v in pts.items())
                if key in seen:
                    continue
                seen.add(key)
                stats = route(cell, pts, signals)
                return pair, cell, stats
            except ValueError as e:
                error = str(e)
            if len(seen) > 16:
                break
        if len(seen) > 16:
            break
    raise ValueError(f"{name}: {len(ranks)} pairs and {len(seen)} routing attempts. {error}")
