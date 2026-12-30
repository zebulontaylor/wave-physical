"""Place a leveled network and its generated pulse trees on SKY130 double rows."""

from collections import defaultdict
import json
from math import ceil, sqrt
from pathlib import Path
import re
from statistics import mean, median
from tempfile import TemporaryDirectory

from surfing.compact_route.squeeze import squeeze
from surfing.grouping.group import Placement, _geometry
from surfing.grouping.place import Rows, clear_gaps, optimize
from surfing.pack_rows.place import DX, DY, MARGIN, boundary, floorplan
from surfing.wires.build import SITE
from surfing.wires.report import digest


class NoFit(ValueError):
    """The requested floorplan has too little legal space for this candidate."""


def read(folder):
    """Load a checked placement plan without interpreting Tcl or needing a DEF."""
    path = Path(folder)
    report = json.loads((path/"preflight.json").read_text())
    for name in ("graph.json", "source.spice", "cells.lef", "placement.tcl", "floorplan.tcl", "graph.v"):
        if digest(path/name) != report["sha256"][name]:
            raise ValueError(f"changed placement input {name}")
    layout = Seed.__new__(Seed)
    layout.graph = json.loads((path/"graph.json").read_text())
    edge = round(1000*layout.graph["core_um"])
    layout.rows = floorplan(edge)
    layout.lef = _geometry((path/"cells.lef").read_text())
    layout.instances, layout.fixed, layout.ports = {}, set(), {}
    orient = {"R0": "N", "MX": "FS", "MY": "FN", "R180": "S"}
    tcl = (path/"placement.tcl").read_text()
    for name, x, y, o, status in re.findall(
            r"^  (\w+) (\d+) (\d+) (R0|MX|MY|R180) (PLACED|FIRM)$", tcl, re.M):
        layout.instances[name] = int(x), int(y), orient[o]
        if status == "FIRM":
            layout.fixed.add(name)
    for name, layer, *coords in re.findall(
            r"^  (\w+) (met[23]) (\d+) (\d+) (\d+) (\d+)$", tcl, re.M):
        layout.ports[name] = layer, *map(int, coords)
    if (layout.tcl() != tcl or layout.instances.keys() != layout.graph["cells"].keys()
            or layout.ports.keys() != layout.graph["ports"].keys()):
        raise ValueError("placement commands do not describe the entire graph")
    Rows(layout)
    boundary(layout.ports, edge+2*MARGIN, edge+2*MARGIN)
    return layout


def core_edge(area, target, depth, chains):
    """Allow two trailing inverter pairs per chain and at least two PDN stripes."""
    edge = max(56, ceil(sqrt(area / target)))
    while True:
        rows = floorplan(edge*1000)
        sites = int(rows[0][3])
        if (len(rows) >= depth+3 and sites >= 48*chains
                and area <= target * len(rows) * sites * SITE):
            return edge
        edge += 1


def targets(pins, graph, drivers, width, sites, rows, *, gate_banks=None):
    """Order each layer by adjacent producers and consumers. Allocate height by area."""
    levels = [[graph["branches"][pulse][1].split(":")[0] for pulse in bank]
              for bank in pins["leaves"]]
    if gate_banks is not None:
        # Static gates have no pulse sink. Place them by their data rails.
        levels[1:] = [[drivers[f"t{i}"] for i in bank] for bank in gate_banks]
    levels.append([drivers[port] for port in pins["q"]])
    neighbors = defaultdict(list)
    for level in levels[1:]:
        for name in level:
            # Either polarity leads to the same driving cell.
            _, conn = graph["cells"][name]
            for pin in ("at", "bt", "ct", "one"):
                if pin in conn:
                    src = drivers[conn[pin]]
                    neighbors[name].append(src)
                    neighbors[src].append(name)

    rank = {k: (i+.5)/len(level) for level in levels for i, k in enumerate(level)}
    for sweep in (levels, levels[::-1])*3:
        for level in sweep:
            level.sort(key=lambda k: mean(rank[n] for n in neighbors[k]))
            rank.update({k: (i+.5)/len(level) for i, k in enumerate(level)})
    total = sum(width[k] for level in levels for k in level)
    used = 0
    goals = {}
    for level in levels:
        size = sum(width[k] for k in level)
        row = rows * (used + size/2)/total - .5
        for k in level:
            goals[k] = rank[k]*sites, row
        used += size
    return goals


def backbone(root, taps, graph, drivers):
    """Follow the last shaper's delayed input back to the common root."""
    cells = graph["cells"]
    wire = cells[drivers[taps[-1]]][1]["b"]
    tail = [pin.split(":")[0] for pin, role in graph["nets"][wire].items()
            if role == "input" and cells[pin.split(":")[0]][0] == "inv"]
    if len(tail) != 1:
        raise ValueError(f"expected one trailing inverter on {wire}")
    chain = tail
    expected = 2*(len(taps)+2)
    while wire != root:
        name = drivers[wire]
        if cells[name][0] != "inv" or len(chain) >= expected:
            raise ValueError(f"invalid inverter chain at {name}")
        chain.append(name)
        wire = cells[name][1]["in"]
    if len(chain) != expected:
        raise ValueError(f"expected {expected} inverters on pulse chain, found {len(chain)}")
    return list(reversed(chain))


def landing(lo, hi, width, target, step=1):
    """Project onto a free interval without leaving a one-site sliver."""
    last = hi-width
    if last < lo or last-lo == step:
        return None
    left = max(lo, min(last, target))
    if left-lo == step:
        return lo
    if last-left == step:
        return last
    return left


def polish(layout, operation, *args, **options):
    """If a row is trapped between two fixed chains, move a neighbor to another gap."""
    try:
        operation(layout, *args, **options)
        return
    except ValueError as error:
        if not str(error).startswith("cannot remove one-site gaps"):
            raise
    rows = Rows(layout)
    while True:
        gaps = [(y, a[1], b[0]) for y, row in rows.row.items() for a,b in zip(row,row[1:])]
        single = next(((y, lo, hi) for y, lo, hi in gaps if hi-lo == DX), None)
        if not single:
            return
        y, lo, hi = single
        candidates = []
        for k, (x, old_y, orient) in layout.instances.items():
            w = rows.width[k]
            if old_y != y or k in layout.fixed or (x+w != lo and x != hi):
                continue
            for new_y, a, b in gaps:
                left = landing(a, b, w, x, DX)
                if left is None:
                    continue
                facing = ("N", "FN", "FS", "S")[2*(rows.orient[new_y] == "FS")+(orient in ("FN", "S"))]
                candidates.append((abs(left-x)+abs(new_y-y), k, left, new_y, facing))
        if not candidates:
            raise NoFit(f"no legal move for a one-site gap at {lo}, {y}")
        _, name, x, dest, orientation = min(candidates)
        rows.remove(name, *layout.instances[name][:2])
        rows.add(name, x, dest)
        layout.instances[name] = x, dest, orientation


class Seed(Placement):
    """Create a legal initial placement directly from the deck, without a seed DEF."""

    def __init__(self, d, graph, lef):
        self.graph = graph
        self.lef = _geometry(lef)
        self.instances, self.fixed, self.ports = {}, set(), {}
        self.rows = floorplan(round(1000*graph["core_um"]))
        x0, y0, _, count, _ = self.rows[0]
        n, sites = len(self.rows), int(count)
        free = [[(0, sites)] for _ in range(n)]
        width = {k: self.lef[self.kind(k)][0]//DX for k in graph["cells"]}

        def put(name, row, left, fixed=False):
            right = left + width[name]
            for i, (lo, hi) in enumerate(free[row]):
                if lo <= left and right <= hi:
                    free[row][i:i+1] = [(a,b) for a,b in ((lo,left),(right,hi)) if a < b]
                    break
            else:
                raise NoFit(f"no room for {name} on row {row} at site {left}")
            self.instances[name] = int(x0)+left*DX, int(y0)+row*DY, self.rows[row][2]
            if fixed:
                self.fixed.add(name)
            return right

        # Consecutive rows keep each inverter pair, shaper and active branch
        # drivers together. Terminating loads stay beside their actual driver.
        drivers = {wire: next(pin.split(":")[0] for pin, role in terms.items() if role == "output")
                   for wire, terms in graph["nets"].items()}
        chains = d["pins"]["spines"]
        for i, taps in enumerate(chains):
            chain = backbone(d["pins"]["root"], taps, graph, drivers)
            members = set(chain)
            start = (n-len(taps)-2)//2
            base = round(sites*(i+.5)/len(chains))-width[chain[0]]-width[chain[1]]
            for j in range(len(taps)+2):
                row = start+j
                neg, clk = chain[2*j:2*j+2]
                x = put(neg, row, base, True)
                x = put(clk, row, x, True)
                if j < len(taps):
                    x = put(drivers[taps[j]], row, x, True)
                    for pin, role in sorted(graph["nets"][taps[j]].items()):
                        if role == "input":
                            x = put(pin.split(":")[0], row, x, True)
                left = base
                for driver in (neg, clk):
                    wire = graph["cells"][driver][1]["out"]
                    for pin in graph["nets"][wire]:
                        name = pin.split(":")[0]
                        if name not in members and graph["cells"][name][0] == "inv":
                            left -= width[name]
                            put(name, row, left, True)

        gate_banks = None
        if "selection" in d:
            from surfing.compile.emit import levels
            gate_banks = levels(d["graph"])[1:]
        goals = targets(d["pins"], graph, drivers, width, sites, n, gate_banks=gate_banks)
        for k in graph["cells"].keys()-self.fixed-goals.keys():
            net = graph["cells"][k][1]["out"]
            loads = [goals[p.split(":")[0]] for p, role in graph["nets"][net].items()
                     if role == "input"]
            goals[k] = tuple(map(mean, zip(*loads)))
        for k in sorted(goals, key=lambda k: (-width[k], goals[k], k)):
            tx, ty = goals[k]
            target = tx-width[k]/2
            best = None
            # Once the vertical displacement alone exceeds the best squared
            # distance, no remaining row can improve the choice.
            for row in sorted(range(n), key=lambda y: abs(y-ty)):
                vertical = ((row-ty)*DY)**2
                if best and vertical > best[0]:
                    break
                for lo, hi in free[row]:
                    left = landing(lo, hi, width[k], round(target))
                    if left is not None:
                        trial = ((target-left)*DX)**2 + vertical, row, left
                        if best is None or trial < best:
                            best = trial
            if not best:
                raise NoFit(f"no free interval for {k} ({width[k]} sites)")
            _, row, left = best
            put(k, row, left)
        clear_gaps(self)
        self.place_ports()

    def place_ports(self):
        """Reserve at least two routing tracks between port centres."""
        die = round(1000*self.graph["core_um"]) + 2*MARGIN
        used = defaultdict(set)
        for k in sorted(self.graph["ports"]):
            x, y = map(median, zip(*(self.pin(p) for p in self.graph["nets"][k] if p != k)))
            options = []
            for layer, pitch, target, depth in (("met2", DX, x, y), ("met3", 680, y, x)):
                for high in (False, True):
                    for i in range(4, die//pitch-4):
                        if i not in used[layer, high]:
                            track = pitch*i + pitch//2
                            cost = abs(track-target) + (die-depth if high else depth)
                            options.append((cost, layer, high, i, track))
            if not options:
                raise NoFit(f"no free boundary track for {k}")
            _, layer, high, i, t = min(options)
            used[layer, high].update((i-1, i, i+1))
            if layer == "met2":
                y = die-485 if high else 0
                self.ports[k] = layer, t-70, y, t+70, y+485
            else:
                x = die-800 if high else 0
                self.ports[k] = layer, x, t-150, x+800, t+150
        boundary(self.ports, die, die)

    def refine(self, *, seed=37):
        """Shorten rails and timing wires while preserving every pulse assignment."""
        polish(self, optimize)
        with TemporaryDirectory() as work:
            polish(self, squeeze, Path(work), seed=seed, passes=140, tx=42, logic=42, leaf=.30, fill=.71)
        polish(self, optimize)
        self.place_ports()
        Rows(self)
