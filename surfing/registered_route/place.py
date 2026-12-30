"""Place the registered interface on HD rows above and below a routed dot."""

from functools import lru_cache
import json
import re

from surfing.grouping.group import Placement, hpwl
from surfing.grouping.place import Rows

DX, DY = 460, 2720  # nm per HD site
BOTTOM, TOP = 6, 4


def match(items, slots, cost):
    """Assign one item per slot at minimum total cost, breaking ties by item."""
    if len(items) != len(slots):
        raise ValueError("different numbers of items and slots")

    @lru_cache(None)
    def best(rest):
        if not rest:
            return 0, ()
        slot = slots[len(slots)-len(rest)]
        scores = []
        for i, item in enumerate(rest):
            total, order = best(rest[:i]+rest[i+1:])
            scores.append((total+cost[item, slot], (item,)+order))
        return min(scores)

    return best(tuple(items))[1]


def pack(sites, groups):
    """Minimize squared displacement for ordered (width, target centre) groups."""
    # Two free sites between clusters avoid isolated single-site gaps.
    prev = {0: (0, [])}
    for width, target in groups:
        best = None
        row = {}
        for x in range(0, sites-width+1):
            if x in prev and (best is None or prev[x] < best):
                best = prev[x]
            if best is not None and x != 1 and sites-x-width != 1:
                row[x+width+2] = best[0] + (2*x+width-2*target)**2, best[1] + [x]
        prev = row
    if not prev:
        raise ValueError("insufficient sites for interface cells")
    return min(prev.values())[1]


class Strip:
    """Single-height rows. Coordinates are site offsets from the lower left."""

    def __init__(self, graph, x, y, sites, rows):
        self.graph = graph
        self.x, self.y = x, y
        self.sites = sites
        self.rows = [[] for _ in range(rows)]
        self.cells = {}
        self.ports = {}

    def width(self, name):
        return self.graph["widths"][self.graph["physical_kinds"][name]]

    def put(self, name, site, row, flip=False):
        width = self.width(name)
        if name in self.cells or not (0 <= site <= self.sites-width and 0 <= row < len(self.rows)):
            raise ValueError(f"invalid location for {name}")
        self.rows[row].append((site, site+width))
        orient = ("N", "FN", "FS", "S")[2*(row % 2)+flip]
        self.cells[name] = self.x+site*DX, self.y+row*DY, orient

    def check(self):
        for row in self.rows:
            last = 0
            for left, right in sorted(row) + [(self.sites, self.sites)]:
                if left < last or left == last+1:
                    raise ValueError(f"overlap or single-site gap at {self.y}, site {left}")
                last = right

    def port(self, name, site, y):
        used = {p[1]+70 for p in self.ports.values()}
        x = min((self.x+i*DX+DX//2 for i in range(self.sites)
                 if self.x+i*DX+DX//2 not in used), key=lambda a: abs(a-self.x-site*DX))
        self.ports[name] = "met2", x-70, y, x+70, y+485

    def drivers(self, row, targets):
        groups = [(self.width(name), centre) for name, centre in targets]
        for (name, _), x in zip(targets, pack(self.sites, groups), strict=True):
            self.put(name, x, row)


def drive_cost(source, sinks):
    """Limit both the total pin span and the longest driver-to-transmitter arm."""
    longest = max(hpwl([source, pin]) for pin in sinks)
    return hpwl([source, *sinks])**2 + longest**2


def assign_banks(strip, tx, groups, banks, width, inner_gap=0):
    """Match bits within each bank, then match whole clock groups to banks."""
    costs, assignments = {}, {}
    for arm, bits in enumerate(groups):
        for centre, slots in banks.items():
            local = {}
            for side, row in slots:
                extra = inner_gap if side != slots[0][0] else 0
                x = strip.x+(centre+side*(width+extra-strip.width("xboost0")//4))*DX
                y = strip.y+row*DY+DY//2
                for i in bits:
                    local[i, (side, row)] = drive_cost((x, y), tx[i])
            order = match(bits, slots, local)
            costs[arm, centre] = sum(local[key] for key in zip(order, slots, strict=True))
            assignments[arm, centre] = order

    centres = list(banks)
    for arm, centre in zip(match(range(len(groups)), centres, costs), centres, strict=True):
        slots = banks[centre]
        yield arm, centre, zip(assignments[arm, centre], slots, strict=True)


def folded_launch(strip, core, *, tile=False):
    """Give each clock arm six outer slots plus two shared inner slots."""
    graph = strip.graph
    domains = 2 if tile else 1
    groups = [[] for _ in range(domains*4)]
    tx = {}
    for i in range(domains*32):
        gate = graph["cells"][f"xl{i}"][1]["GATE_N"]
        groups[int(gate.removeprefix("lc"))].append(i)
        tx[i] = [core.pin(pin) for pin, io in graph["nets"][f"d{i}"].items() if io == "input"]
        if len(tx[i]) != domains:
            raise ValueError(f"wrong transmitter count on d{i}")

    def chain(i):
        if tile:
            return f"xinv{i}", f"xl{i}", f"xboost{i}"
        return f"xl{i}", f"xdb{i}", f"xboost{i}"

    # Each domain reserves a central gap for the spine driver. On either
    # side, two banks share one column by alternating its four data rows.
    width = sum(strip.width(name) for name in chain(0))
    span = (strip.sites-2*(domains-1))//domains
    pair = (span-13)//2
    # Keep room for HD well taps in the loaded tile, including at the
    # outside edges and where two data chains face one another.
    gap = 2 if graph.get("spares") else 0
    if pair < 3*width+3*gap+2:
        raise ValueError("insufficient sites for folded launch banks")
    banks = {}
    for col in range(domains):
        start = col*(span+2)
        for left in (start, start+span-pair):
            for side, centre, inner in ((-1, left+width+gap, (0, 4)),
                                        (1, left+pair-width-gap, (1, 5))):
                banks[centre] = [(side, r) for r in range(6)] + [(-side, r) for r in inner]
        # Use the vacant middle rows for the two clock chains. Their
        # intermediate stages fit between the local latch-clock buffers.
        for row, bank in ([(2, col+2), (3, col)] if tile else [(3, 0)]):
            prefix = f"xk{bank}_" if tile else "x"
            spine = f"xspine{bank}" if tile else "xspine"
            first = width+gap+strip.width("xlc0")+2
            second = pair-first-strip.width(prefix+"sp1")
            for name, offset in ((prefix+"sp0", first), (prefix+"sp1", second)):
                site = span-offset-strip.width(name) if col else offset
                strip.put(name, start+site, row, bool(col))
            strip.put(spine, start+(span-strip.width(spine))//2, row, bool(col))

    for arm, centre, order in assign_banks(strip, tx, groups, banks, width, gap):
        slots = banks[centre]
        clock = f"xlc{arm}"
        right = slots[0][0] > 0
        strip.put(clock, centre-strip.width(clock) if right else centre, 2, not right)
        for i, (side, row) in order:
            start = centre if side == slots[0][0] else centre+side*gap
            site = start
            for name in chain(i):
                size = strip.width(name)
                strip.put(name, site-size if side < 0 else site, row, side < 0)
                site += side*size
            if tile:
                x = strip.x+(start+side*4)*DX
                y = strip.y+row*DY+1020
                strip.ports[f"ext{i}"] = "met3", x-400, y-150, x+400, y+150
            else:
                strip.port(f"ext{i}", centre+side*(3+row*2), 0)


def launch(strip, core):
    """Face latch gates inward and match driver slots to transmitter D pins."""
    tx = {i: core.pin(f"xtx{i}:d") for i in range(32)}
    banks = [[] for _ in range(4)]
    for i in tx:
        gate = strip.graph["cells"][f"xl{i}"][1]["GATE_N"]
        banks[int(gate.removeprefix("lc"))].append(i)
    half = sum(strip.width(name) for name in ("xl0", "xdb0", "xboost0"))
    centres = [(sum(tx[i][0] for i in bank)//8-strip.x)//DX for bank in banks]
    starts = pack(strip.sites, [(2*half, c) for c in centres])
    for arm, bank in enumerate(banks):
        if len(bank) != 8:
            raise ValueError("each launch clock must drive eight latches")
        middle = starts[arm]+half
        clock = f"xlc{arm}"
        strip.put(clock, middle-strip.width(clock)//2, 2)
        # The driver output patch occupies the outer half of the cell.
        slots = [(sign, row) for sign in (-1, 1) for row in (0, 1, 3, 4)]
        cost = {}
        for i in bank:
            x, y = tx[i]
            for sign, row in slots:
                px = strip.x + (middle+sign*(half-strip.width("xboost0")//4))*DX
                py = strip.y + row*DY + DY//2
                cost[i, (sign, row)] = (abs(px-x)+abs(py-y))**2
        order = match(bank, slots, cost)
        for i, (sign, row) in zip(order, slots, strict=True):
            site = middle
            for name in (f"xl{i}", f"xdb{i}", f"xboost{i}"):
                width = strip.width(name)
                strip.put(name, site-width if sign < 0 else site, row, sign < 0)
                site += sign*width
            strip.port(f"ext{i}", middle+sign*(3+row*2), 0)
    # Separate the first two driver stages by about 16 µm each. The
    # standalone powered test used 3 fF between these stages.
    root = [core.pin(pin)[0] for pin in core.graph["nets"]["clk"] if ":" in pin]
    spine = (sum(root)//len(root)-strip.x)//DX
    strip.drivers(5, [("xsp0", spine-70), ("xsp1", spine-35), ("xspine", spine)])


def capture(strip, core, die_height, *, bank=None, mirror=None):
    """Cluster DFFs by shared clock leaf, then fit the branches to the DFFs."""
    width = strip.width("xout0")
    prefix = "x" if bank is None else f"xk{bank}_"
    first = 0 if bank is None else 10*bank
    rx = {}
    for i in range(first, first+10):
        x = core.pin(f"xrx{i}:q")[0]
        if mirror is not None:
            x = 2*mirror-x
        rx[i] = (x-strip.x)//DX
    groups = {}
    for i in rx:
        clk = strip.graph["cells"][f"xout{i}"][1]["CLK"]
        groups.setdefault("x"+clk, []).append(i)
    targets = [(width*len(bits), sum(rx[i] for i in bits)//len(bits)) for bits in groups.values()]
    starts = pack(strip.sites, targets)
    centres = []
    for (name, bits), x in zip(groups.items(), starts, strict=True):
        for j, i in enumerate(sorted(bits, key=rx.get)):
            strip.put(f"xout{i}", x+j*width, 0, j == 0)
            strip.port(f"out{i}", x+2 if j == 0 else x+2*width-2, die_height-485)
        centres.append(x+width)
    if strip.graph.get("spares"):
        # Put each inverter input next to its clock driver while keeping
        # the driver aligned with the flops on the adjacent row.
        loads = [prefix+f"load{i}" for i in range(len(groups))]
        targets = [(strip.width(name)+strip.width(load), c-strip.width(load)//2)
                   for name, load, c in zip(groups, loads, centres, strict=True)]
        for name, load, x in zip(groups, loads, pack(strip.sites, targets), strict=True):
            if "x"+strip.graph["cells"][load][1]["A"] != name:
                raise ValueError(f"wrong capture clock on {load}")
            strip.put(load, x, 1, True)
            strip.put(name, x+strip.width(load), 1)
    else:
        strip.drivers(1, list(zip(groups, centres, strict=True)))
    # Longer connections between the two late inverters approximate the
    # extra 2 fF on that path in the measured interface.
    branches = [(name+"b", c-(24 if name.startswith(prefix+"cap2") else 0))
                for name, c in zip(groups, centres, strict=True)]
    a, b, _, d, e, f = centres
    early = ["x"+strip.graph["cells"][prefix+f"cap0_{i}b"][1]["A"] for i in range(2)]
    if early[0] == early[1]:
        roots = [(early[0], (a+b)//2)]
    else:
        # Give both independent drivers a short local run to the inverter.
        roots = [(early[0], a-12), (early[1], b-12)]
    roots.append((prefix+"caproot1", d-66))
    strip.drivers(2, sorted(branches+roots, key=lambda p: p[1]))
    # Carry the late clock toward the upper bits. Target 5, 3, 3 and 4 fF
    # in that order using 0.15 fF/µm as a placement estimate.
    last = (e+f)//2-60
    strip.drivers(3, [(prefix+"cappa", last-160), (prefix+"capz0", last-88),
                      (prefix+"capz1", last-44), (prefix+"caproot2", last)])
    if bank is None:
        strip.port("clear", sum(rx.values())//len(rx), die_height-485)


def grid(graph, hd_rows, *, tile=False):
    """Return sites per row, custom rows per dot and the die envelope in nm."""
    from surfing.registered_route.run import dimensions
    width, height, sites, rows = dimensions(tile, graph["profile"])
    die = round((width+20)*1000), round((height+20)*1000)+hd_rows*DY
    return sites, rows, die


def template(source, graph, sites, rows):
    """Load the fixed custom cells and validate the original double-height grid."""
    core = Placement(source)
    Rows(core)
    expected = [("10120", str(10880+2*DY*i), ("N", "FS")[i % 2], str(sites), str(DX))
                for i in range(rows)]
    if core.rows != expected:
        raise ValueError("unexpected source floorplan")
    if any(core.kind(k) != graph["physical_kinds"][k] for k in core.instances):
        raise ValueError("core master changed")
    return core


def dot_layout(source, graph):
    sites, rows, die = grid(graph, BOTTOM+TOP)
    core = template(source, graph, sites, rows)
    x0, y0, _, sites, _ = core.rows[0]
    x, y, n = map(int, (x0, y0, sites))
    core.instances = {k: (a, b+BOTTOM*DY, o) for k, (a, b, o) in core.instances.items()}
    height = die[1]
    bottom = Strip(graph, x, y, n, BOTTOM)
    top = Strip(graph, x, y+(BOTTOM+2*len(core.rows))*DY, n, TOP)
    if graph["profile"] == "folded":
        folded_launch(bottom, core)
    else:
        launch(bottom, core)
    capture(top, core, height)
    core.ports = {}
    for strip in (bottom, top):
        strip.check()
        core.instances.update(strip.cells)
        core.ports.update(strip.ports)
    # Feed the root from an upper-metal source between the register banks.
    cx = x+n*DX//2
    cy = (height//2//680)*680+340
    core.ports["clk"] = "met3", cx-400, cy-150, cx+400, cy+150
    if core.ports.keys() != graph["ports"].keys() or core.instances.keys() != graph["cells"].keys():
        raise ValueError("register placement does not cover the graph")
    core.fixed = set(core.instances)
    return core


def placement(source, graph):
    """Return bottom and top HD row counts and Tcl fixing both banks and core."""
    return BOTTOM, TOP, dot_layout(source, graph).tcl()


def check_def(text, graph, layout, bands, die):
    """Check the generated row grid, every master and location, and absolute pin boxes."""
    if ("UNITS DISTANCE MICRONS 1000 ;" not in text or
            f"DIEAREA ( 0 0 ) ( {die[0]} {die[1]} ) ;" not in text):
        raise ValueError("wrong die size or DEF units")
    x, y, _, sites, _ = layout.rows[0]
    x, y, sites = map(int, (x, y, sites))
    origin = y
    rows = []
    for site, count in bands:
        for r in range(count):
            orient = ("N", "FS")[r % 2]
            rows.append(f"ROW ROW_{len(rows)} {site} {x} {y} {orient} DO {sites} BY 1 STEP {DX} 0 ;")
            y += DY if site == "unithd" else 2*DY
    if sorted(re.findall(r"^ROW .*", text, re.M)) != sorted(rows):
        raise ValueError("wrong HD or double-height rows")
    for tag, table in (("COMPONENTS", layout.instances), ("PINS", layout.ports)):
        if f"{tag} {len(table)} ;" not in text:
            raise ValueError(f"unexpected {tag} count")
    cells = re.findall(
        r" - (\w+) (\w+) \+ FIXED \( (\d+) (\d+) \) (N|FS|S|FN) ;", text)
    if len(cells) != len(layout.instances) or {r[0] for r in cells} != layout.instances.keys():
        raise ValueError("missing or repeated placed instance")
    for name, kind, a, b, orient in cells:
        if (kind != graph["physical_kinds"][name] or
                (int(a), int(b), orient) != layout.instances[name]):
            raise ValueError(f"unexpected placement for {name}")
    pins = re.findall(
        r" - (\w+) \+ NET \1 \+ DIRECTION (\w+) \+ USE SIGNAL\s+\+ PORT\s+"
        r"\+ LAYER (\w+) \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)\s+"
        r"\+ PLACED \( (\d+) (\d+) \) N ;", text)
    if len(pins) != len(layout.ports) or {r[0] for r in pins} != layout.ports.keys():
        raise ValueError("missing or repeated placed port")
    for name, direction, layer, *coords in pins:
        a, b, c, d, px, py = map(int, coords)
        if (direction.lower() != graph["ports"][name] or
                (layer, px+a, py+b, px+c, py+d) != layout.ports[name]):
            raise ValueError(f"unexpected port geometry for {name}")
    return dict(instances=len(cells), ports=len(pins), rows=len(rows), sites_per_row=sites,
                die_um=[v/1000 for v in die], placed_core_area_um2=round((y-origin)*sites*DX/1e6, 4))


def check_output(path, graph, layout, bands, die):
    if ((path/"placement.tcl").read_text() != layout.tcl() or
            graph["hd_rows"] != [n for kind, n in bands if kind == "unithd"]):
        raise ValueError("placement differs from regenerated interface")
    result = check_def((path/"placed.def").read_text(), graph, layout, bands, die)
    if (path/"routed.def").is_file():
        check_def((path/"routed.def").read_text(), graph, layout, bands, die)
    return result


def check_layout(source, path):
    """Rebuild placement from the source and compare with OpenROAD's written DEF."""
    graph = json.loads((path/"graph.json").read_text())
    layout = dot_layout(source, graph)
    bands = [("unithd", BOTTOM), ("unithddbl", len(layout.rows)), ("unithd", TOP)]
    _, _, die = grid(graph, BOTTOM+TOP)
    return check_output(path, graph, layout, bands, die)
