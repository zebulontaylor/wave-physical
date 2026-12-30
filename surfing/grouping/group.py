"""Assign equivalent timing loads to nearby leaves on the same tap."""

from collections import defaultdict
from itertools import combinations
import json
from pathlib import Path
import re


def _geometry(text):
    """Read the rectangular pin access shapes in wires/build.py's LEF."""
    offsets = {}
    for name, body in re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$", text, re.M | re.S):
        if not re.search(r"ORIGIN 0 0 ;", body):
            raise ValueError(f"nonzero origin on {name}")
        width, height = re.search(r"SIZE (\S+) BY (\S+)", body).groups()
        pins = {}
        for pin, block in re.findall(r"^ +PIN (\w+)\s+(.*?)^ +END \1$", body, re.M | re.S):
            if pin in ("vss", "vdd"):
                continue
            shapes = re.findall(r"RECT (\S+) (\S+) (\S+) (\S+) ;", block)
            rectangles = [tuple(round(float(x)*1000) for x in box) for box in shapes]
            # For a pin with internal strips, use the centre of its broadest
            # access patch. A long, narrow strip may not admit a via.
            x1, y1, x2, y2 = max(rectangles, key=lambda p: min(p[2]-p[0], p[3]-p[1]))
            pins[pin] = ((x1+x2)//2, (y1+y2)//2)
        offsets[name] = round(float(width)*1000), round(float(height)*1000), pins
    return offsets


class Placement:
    """The placement and netlist of a wires build. Positions are in nm."""

    def __init__(self, source):
        source = Path(source)
        self.graph = json.loads((source / 'graph.json').read_text())
        self.lef = _geometry((source / 'cells.lef').read_text())
        text = (source / 'placed.def').read_text()
        if "UNITS DISTANCE MICRONS 1000 ;" not in text:
            raise ValueError("expected DEF coordinates in nm")
        self.rows = re.findall(
            r"^ROW \w+ unithddbl (\d+) (\d+) (N|FS) DO (\d+) BY 1 STEP (\d+) 0 ;", text, re.M)
        self.instances = {}
        self.fixed = set()
        cells = self.graph['cells']
        for name, kind, status, x, y, orient in re.findall(
                r" - (\w+) (\w+) \+ (PLACED|FIXED) \( (\d+) (\d+) \) (N|FS|S|FN) ;", text):
            if name in self.instances or kind != self.kind(name):
                raise ValueError(f"invalid cell {name}")
            if status == "FIXED":
                self.fixed.add(name)
            self.instances[name] = (int(x), int(y), orient)
        if self.instances.keys() != cells.keys():
            raise ValueError("incomplete DEF placement")
        self.ports = {}
        for name, layer, *coords in re.findall(
                r" - (\w+) \+ NET \1 \+ DIRECTION \w+ \+ USE SIGNAL\s+\+ PORT\s+"
                r"\+ LAYER (\w+) \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)\s+"
                r"\+ PLACED \( (\d+) (\d+) \) N ;", text):
            a, b, c, d, x, y = map(int, coords)
            self.ports[name] = (layer, x+a, y+b, x+c, y+d)
        if self.ports.keys() != self.graph['ports'].keys():
            raise ValueError("incomplete DEF port placement")

    def kind(self, name):
        """Parallel drivers share one logical instance and a wider LEF master."""
        if "physical_kinds" in self.graph:
            return self.graph["physical_kinds"][name]
        return self.graph["cells"][name][0]

    def pin(self, key):
        if key in self.ports:
            _, x1, y1, x2, y2 = self.ports[key]
            return (x1+x2)//2, (y1+y2)//2
        inst, pin = key.split(":")
        kind = self.kind(inst)
        x, y, orient = self.instances[inst]
        width, height, pins = self.lef[kind]
        dx, dy = pins[pin]
        return (x + (width-dx if orient in ("FN", "S") else dx),
                y + (height-dy if orient in ("FS", "S") else dy))

    def tcl(self):
        """Apply cell and port coordinates after linking the new netlist."""
        orient = {"N": "R0", "FS": "MX", "FN": "MY", "S": "R180"}
        rows = ["set block [ord::get_db_block]", "foreach {name x y orient status} {"]
        for name, (x, y, o) in self.instances.items():
            status = "FIRM" if name in self.fixed else "PLACED"
            rows.append(f"  {name} {x} {y} {orient[o]} {status}")
        rows.extend(["} {", "  set inst [$block findInst $name]",
                     "  $inst setOrient $orient", "  $inst setLocation $x $y",
                     "  $inst setPlacementStatus $status", "}",
                     "foreach {name layer x1 y1 x2 y2} {"])
        for name, (layer, x1, y1, x2, y2) in self.ports.items():
            rows.append(f"  {name} {layer} {x1} {y1} {x2} {y2}")
        rows.extend(["} {", "  set pin [odb::dbBPin_create [$block findBTerm $name]]",
                     "  $pin setPlacementStatus PLACED",
                     "  odb::dbBox_create $pin [[ord::get_db_tech] findLayer $layer] $x1 $y1 $x2 $y2",
                     "}", ""])
        return "\n".join(rows)


def _layout(source, localize, pair_taps, shorten):
    if pair_taps and not localize:
        raise ValueError("pairing branches requires local placement")
    if shorten and not localize:
        raise ValueError("shortening rails requires local placement")
    layout = Placement(source)
    if localize:
        from .place import optimize
        optimize(layout, pair_taps=pair_taps, shorten=shorten)
    return layout


def placement_tcl(source, *, localize=False, pair_taps=False, shorten=False):
    """Return placement Tcl for use in place of global_placement through detailed_placement."""
    return _layout(source, localize, pair_taps, shorten).tcl()


def hpwl(points):
    x, y = zip(*points)
    return max(x)-min(x) + max(y)-min(y)


def _cost(fixed, sinks):
    """Penalize large spans and distant loads more than short local wires."""
    x, y = fixed[0]
    span = hpwl(fixed+sinks)
    distance = sum((abs(x-a)+abs(y-b))**2 for a, b in sinks)
    return span*(span+80_000) + distance//len(sinks)


def _swap(groups, fixed, locations):
    """Swap loads until no pair on a tap improves the routing estimate."""
    coords = {leaf: [locations[p] for p in pins] for leaf, pins in groups.items()}
    costs = {leaf: _cost(fixed[leaf], pts) for leaf, pts in coords.items()}
    changed = True
    while changed:
        changed = False
        for a, b in combinations(groups, 2):
            pa, pb = coords[a], coords[b]
            for i in range(len(pa)):
                for j in range(len(pb)):
                    pa[i], pb[j] = pb[j], pa[i]
                    ca, cb = _cost(fixed[a], pa), _cost(fixed[b], pb)
                    if ca+cb < costs[a]+costs[b]:
                        costs[a], costs[b] = ca, cb
                        groups[a][i], groups[b][j] = groups[b][j], groups[a][i]
                        changed = True
                    else:
                        pa[i], pb[j] = pb[j], pa[i]


def assignment(layout):
    """Return the new f* node for each original wire slot. Pads stay attached."""
    graph = layout.graph
    taps = defaultdict(lambda: defaultdict(list))
    roles = {}
    locations = {}
    for wire, (src, sink) in sorted(graph["branches"].items()):
        if re.fullmatch(r"f\d+", wire):
            # Each launch occupies two gate slots. Only exchange like loads.
            tap = src.rsplit("_", 1)[0]
            role = sink.rsplit(":", 1)[1]
            if role not in ("launch", "fast") or role != roles.setdefault(tap, role):
                raise ValueError(f"incompatible loads on {tap}")
            taps[tap][src].append(wire)
            locations[wire] = layout.pin(sink)
    mapping = {}
    for groups in taps.values():
        original = {k: v.copy() for k, v in groups.items()}
        fixed = {}
        for leaf in groups:
            fixed[leaf] = [layout.pin("x"+leaf+":out")]
            fixed[leaf].extend(layout.pin(k) for k in graph["nets"][leaf] if k.startswith("cpad"))
        _swap(groups, fixed, locations)
        for leaf, pins in groups.items():
            mapping.update(zip(original[leaf], pins, strict=True))
    return mapping


def regroup(deck, source, *, localize=False, pair_taps=False, shorten=False):
    """Rewire the pi sections. Retain gate labels, topology and loads per leaf."""
    from surfing.wires.build import connectivity

    layout = _layout(source, localize, pair_taps, shorten)
    graph = layout.graph
    current = connectivity(deck)
    if any(current[k] != graph[k] for k in ("cells", "nets", "ports", "branches")):
        raise ValueError("source placement and deck have different connectivity")
    return rewire(deck, assignment(layout))


def rewire(deck, mapping):
    """Move each far wire capacitor with its resistor's destination alias."""
    pattern = (r"^R(p\d+_\d+_l\d+p\d+) (p\d+_\d+_l\d+) (f\d+) ([^\n]+)\n"
               r"Cwire\1b \3 ")

    def rewrite(match):
        label, src, pin, value = match.groups()
        new = mapping[pin]
        return f"R{label} {src} {new} {value}\nCwire{label}b {new} "

    result, count = re.subn(pattern, rewrite, deck, flags=re.M)
    if not mapping or count != len(mapping) or set(mapping.values()) != mapping.keys():
        raise ValueError("incomplete tree wire permutation")
    return result
