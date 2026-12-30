"""Convert ordered transistor rows to SKY130A shapes and accessible M1 terminals."""

from collections import Counter, defaultdict
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
DEST = SURF.parent/"build/surfing/autocell"
LAYOUT = SURF/"layout"
sys.path.insert(0, str(LAYOUT))

from cells import Cell, HEIGHT
from place import BODY as SUPPLY, MAX_WIDTH, MAX_SPAN, MAX_COMPLEMENTARY

GATE_Y = {"n": 2140, "p": 2740}
DIFF_Y = {"n": 1000, "p": 4440}


def strips(row, reach):
    """Emit the end points and shared contacts of each continuous diffusion run."""
    for i, p in enumerate(row):
        left = row[i-1] if p.share_left else None
        right = row[i+1] if i+1 < len(row) and row[i+1].share_left else None
        if p.share_left and (i == 0 or left.right != p.left):
            raise ValueError("Shared diffusion requires the same net on both sides")
        if p.x-reach < 920 or p.x % 5:
            raise ValueError("Transistor overlaps the body contacts or leaves the manufacturing grid")
        a = (p.x+left.x)//2 if left else p.x-reach
        b = (p.x+right.x)//2 if right else p.x+reach
        if i and not left and p.x-row[i-1].x < 2*reach+560:
            raise ValueError("Too little space between disconnected diffusion strips")
        if left and p.x-left.x < (650 if p.device.width != left.device.width else 480):
            raise ValueError("Too little space for adjacent gates")
        if min(p.x-a, b-p.x) < 220 or a % 5 or b % 5:
            raise ValueError("Illegal diffusion contact position")
        yield p, a, b, left, right


def transistors(placement, *, reach=460):
    """Draw source/drain contacts once and expose only nets that need metal."""
    rows = placement.rows
    last = max(p.x for row in rows.values() for p in row)
    width = ((last+reach+345+459)//460)*460
    # SKY130 LU.2 requires every diffusion to have a tap within 15 µm.
    dual_tap = width > 14720
    if dual_tap:
        width = ((last+reach+920+459)//460)*460
    if width > MAX_SPAN:
        raise ValueError("Cell exceeds the two-tap span of this row template")
    shared_gates = {(p.x, p.device.g) for p in rows["n"]} == {(p.x, p.device.g) for p in rows["p"]}
    tall = shared_gates and any(p.device.width > MAX_WIDTH["p"] for p in rows["p"])
    cell = Cell(placement.name, width, well=2450 if tall else 2660)
    cell.tap(345)
    if dual_tap:
        cell.tap(width-345)
    ports = tuple(net for net in placement.ports if net not in SUPPLY.values())
    incidence = Counter(ports)
    gates = {}
    contacts = []
    for kind in ("n", "p"):
        edge = 360 if kind == "n" else HEIGHT-360
        for p, a, b, left, right in strips(rows[kind], reach):
            dev = p.device
            w = dev.width
            if dev.kind != kind or dev.b != SUPPLY[kind] or {dev.d, dev.s} != {p.left, p.right}:
                raise ValueError("Inconsistent orientation, polarity or body connection")
            maximum = MAX_COMPLEMENTARY if tall and kind == "p" else MAX_WIDTH[kind]
            if w % 5 or not 420 <= w <= maximum:
                raise ValueError(f"Unsupported {kind} width {w} nm, split wide devices into fingers")
            inner = edge + w if kind == "n" else edge - w
            cell.rect(kind+"diff", a, min(edge, inner), b, max(edge, inner))
            gates[kind, p.x] = dev.g
            if not left:
                contacts.append((kind, a, w, p.left))
            contacts.append((kind, b, min(w, right.device.width) if right else w, p.right))
    incidence.update(gates.values())
    incidence.update(net for _,_,_,net in contacts)
    terminals = defaultdict(list)
    occupied = defaultdict(set)
    for kind, x, _, net in contacts:
        if incidence[net] > 1 or net in SUPPLY.values():
            occupied[DIFF_Y[kind]].add(x)
    for kind, x in gates:
        occupied[GATE_Y[kind]].add(x)

    def contact(net, x, y):
        # Bridge an off-track gate or diffusion contact in local interconnect.
        centre = x//460*460+230
        for landing in (centre, centre-460, centre+460):
            if not 230 <= landing <= cell.width-230:
                continue
            # A 170 nm cut can move 30 nm inside the 290 nm M1 landing.
            left = max((u+340 for u in occupied[y] if u < x), default=0)
            right = min((u-340 for u in occupied[y] if u > x), default=cell.width)
            cut = min(right, max(left, landing))
            if abs(cut-landing) <= 30:
                break
        else:
            raise ValueError(f"No local interconnect escape from {(x, y)}")
        occupied[y].add(cut)
        if x != cut:
            cell.rect("li", min(x, cut)-85, y-165, max(x, cut)+85, y+165)
        if cut == landing:
            cell.contact(landing, y)
        else:
            cell.pad("m1", landing, y, 145, 145)
            cell.pad("mcon", cut, y)
        terminals[net].append((landing, y))

    for kind, x, width, net in contacts:
        if incidence[net] == 1 and net not in SUPPLY.values():
            # The two devices of an unbranched stack already touch.
            continue
        supply = net == SUPPLY[kind]
        cell.diffusion(kind, x, width, supply)
        if not supply:
            y = DIFF_Y[kind]
            cell.wire("li", x, 520 if kind == "n" else HEIGHT-520, x, y)
            contact(net, x, y)

    for (kind, x), net in gates.items():
        common = gates.get(("n", x)) == gates.get(("p", x))
        if common and kind == "p":
            continue
        y = GATE_Y[kind]
        cell.gate(x, 360 if kind == "n" else y, HEIGHT-360 if common or kind == "p" else y)
        cell.pad("poly", x, y, 135, 165)
        cell.pad("pc", x, y)
        contact(net, x, y)
    for name in ports:
        if name not in terminals:
            raise ValueError(f"Port {name} has no physical connection")
    return cell, dict(terminals), ports
