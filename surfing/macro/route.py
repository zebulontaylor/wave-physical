"""Generate the flat SKY130 two-bit adder. Dimensions are in nm."""

from collections import defaultdict
from decimal import Decimal
from itertools import product
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path[:0] = [str(SURF.parent), str(SURF / "layout")]

from cells import Cell, GATES, HEIGHT, surfing
from support import static
from surfing.arithmetic import add2
from surfing.layout import compare

BUILD = SURF.parent / "build/surfing/macro"
TOP = "surfing_add2"
LINKS = 2
WN = .95
SITE = 460
BORDER = 3*SITE
WIDTH = 180*SITE + 2*BORDER


def rows(links):
    # A leading minus mirrors a cell. Numbers leave free sites.
    yield 20, "tx0 tx2 fend0 fneg0 fclk1 f0 fneg1 fclk2 f1 tx1 10 tx3"
    yield 11, "-lo cy fend1 fneg2 fclk3 f2 ax bx"
    for i in range(links):
        yield 16, (f"r{i}_0 r{i}_1 f{i+3} fneg{i+3} fclk{i+4} "
                   f"r{i}_2 r{i}_3")
    n = links+3
    yield 9, f"low cin f{n} fneg{n} fclk{n+1} fend2 gen -prop"
    yield 0, (f"-rx0 s0 -rx1 fneg{n+1} fclk{n+2} fend3 "
              f"fneg{n+2} fclk{n+3} -s1 s2 rx2")


def instances(source):
    library = compare.read("\n".join((SURF / p).read_text() for p in
                                     ("and.spice", "cells/dual.spice", "pulses/chain.spice",
                                      "io/io.spice")))
    cells = {}
    for line in source:
        if not line.startswith("X"):
            continue
        (name, *ports, model), args = compare.split(line)
        if name[1:] in cells:
            raise ValueError(f"Duplicate instance {name}")
        params = {key: Decimal(v) for key, v in args.items()}
        pins = dict(zip(library[model][0], ports, strict=True))
        if model == "inv":
            size = int(params["wn"]*100)
            kind = {70: "inv_070", 80: "inv_080", 95: "inv"}[size]
        else:
            kind = model
        layout = surfing(kind) if kind in GATES else static(kind)
        if set(pins) != layout.pins.keys() | {"vdd"}:
            raise ValueError(line)
        ref = list(compare.flatten(library, model, params, name+"_", ports))
        cells[name[1:]] = layout, pins, ref
    return cells


def tracks(ports, start, stop):
    """Keep each M2 extension inside its cell and clear of pins on the same track."""
    for x, y, pin in ports:
        left = max((u for u, v, _ in ports if v == y and u < x), default=None)
        right = min((u for u, v, _ in ports if v == y and u > x), default=None)
        lo = max(start+260, x-2070, (left+x)//2+260 if left else 0)
        hi = min(stop-260, x+2070, (right+x)//2-260 if right else stop)
        options = [t for t in range(345, stop, 690) if lo <= t <= hi]
        if not options:
            raise ValueError(f"No signal access at {x} on {pin}")
        yield x, y, options, pin


class Layout(Cell):
    def __init__(self, name, width, placement, source):
        self.name = name
        self.width = width
        self.rects, self.labels, self.pins, self.offset = [], {}, {}, 0
        self.instances = instances(source)
        self.rows = list(placement)
        self.placement = {}
        self.terminals = defaultdict(list)
        for row, (skip, names) in enumerate(self.rows):
            x = BORDER + skip*SITE
            for item in names.split():
                if item.isdecimal():
                    x += int(item)*SITE
                else:
                    x = self.place(item.lstrip("-"), x, row, item.startswith("-"))
            if x > self.width-BORDER:
                raise ValueError(f"Row {row} extends to {x}")
        if self.instances.keys() != self.placement.keys():
            raise ValueError("Placement differs from netlist")
        self.supplies()
        self.route()

    def place(self, name, start, row, mirror):
        if name in self.placement:
            raise ValueError(name)
        cell, pins, _ = self.instances[name]
        stop = start+cell.width
        self.placement[name] = [cell.name, start, row, mirror]

        def pos(x, y):
            return (stop-x if mirror else start+x, row*HEIGHT+(HEIGHT-y if row % 2 else y))

        for layer, x0, y0, x1, y1 in cell.rects:
            a, b = pos(x0, y0)
            c, d = pos(x1, y1)
            # Replace contacts on shared rails with a single row of cuts.
            if layer != "mcon" or (y0+y1)//2 not in (0, HEIGHT):
                self.rect(layer, min(a, c), min(b, d), max(a, c), max(b, d))
        ports = sorted((*pos(x, y), pin) for pin, (x, y) in cell.pins.items())
        for x, y, tx, pin in tracks(ports, start, stop):
            net = pins[pin]
            if net not in self.labels:
                self.label(net, "m2", x, y+170)
            self.terminals[net].append((x, y, tx, name, pin))
        return stop

    def supplies(self):
        """Metal 1 forms alternating supply strips. Side straps join like rails."""
        for row in range(len(self.rows)):
            y = (row + row % 2)*HEIGHT
            a, b = (y-HEIGHT, y-2660) if row % 2 else (y+2660, y+HEIGHT)
            self.rect("nwell", BORDER, a, self.width-BORDER, b)
        for row in range(len(self.rows)+1):
            y = row*HEIGHT
            self.rect("m1", 0, y-170, self.width, y+170)
            self.rect("li", BORDER, y-165, self.width-BORDER, y+165)
            for x in range(BORDER+230, self.width-BORDER, SITE):
                self.pad("mcon", x, y)
            offset = 1000 if row % 2 else 350
            for x in (offset, self.width-offset):
                self.pad("v1", x, y, 130, 130)
        for net, offset in (("vss", 350), ("vdd", 1000)):
            for x in (offset, self.width-offset):
                self.rect("m2", x-230, -170, x+230, len(self.rows)*HEIGHT+170)
            self.label(net, "m2", offset, HEIGHT//2)

    def route(self):
        """One horizontal metal 4 track per net. Reserve each metal 3 access stub."""
        columns = defaultdict(list)
        rows = defaultdict(list)
        nets = {key: pts for key, pts in self.terminals.items() if len(pts) > 1}

        def options(key):
            ports = nets[key]
            for lane in range(340, len(self.rows)*HEIGHT, 680):
                candidates = []
                for x, y, tracks, *_ in ports:
                    lo, hi = min(y-320, lane-190), max(y+320, lane+190)
                    allowed = [tx for tx in tracks if not any(
                        top+300 > lo and bottom-300 < hi for bottom, top in columns[tx])]
                    if not allowed:
                        break
                    candidates.append(sorted(allowed, key=lambda tx: abs(x-tx))[:2])
                else:
                    def cost(xs):
                        legs = defaultdict(list)
                        for tx, (_, y, *_) in zip(xs, ports):
                            legs[tx].append(y)
                        return (sum(abs(tx-p[0]) for tx, p in zip(xs, ports)) +
                                sum(max(max(ys), lane)-min(min(ys), lane) for ys in legs.values())
                                + max(xs)-min(xs)+800*len(legs))

                    choices = [xs for xs in product(*candidates)
                               if min(xs) == max(xs) or not any(r >= min(xs) and l <= max(xs)
                                                              for l, r in rows[lane])]
                    if choices:
                        xs = min(choices, key=cost)
                        yield cost(xs), lane, xs

        def priority(key):
            return (not key.startswith("f"), min(len(t) for _, _, t, *_ in nets[key]),
                    -len(nets[key]))

        order = sorted(nets, key=priority)
        for _ in range(10):
            self.routes = {}
            columns.clear()
            rows.clear()
            for key in order:
                choices = list(options(key))
                if not choices:
                    # Reserve tight access first on the next routing pass.
                    order.remove(key)
                    order.insert(0, key)
                    break
                _, lane, xs = min(choices)
                self.routes[key] = (lane, xs)
                for tx, (_, y, *_) in zip(xs, nets[key]):
                    columns[tx].append((min(y-320, lane-190), max(y+320, lane+190)))
                if min(xs) != max(xs):
                    rows[lane].append((min(xs), max(xs)))
            else:
                break
        else:
            raise ValueError(f"Cannot route {key} at {nets[key]}")

        for key, (lane, xs) in self.routes.items():
            for tx, (x, y, *_) in zip(xs, nets[key]):
                self.rect("m2", min(x-140, tx-190), y-140, max(x+140, tx+190), y+140)
                self.pad("v2", tx, y, 140, 140)
                lo, hi = min(y-320, lane-190), max(y+320, lane+190)
                self.rect("m3", tx-190, lo, tx+190, hi)
            left, right = min(xs), max(xs)
            if left < right:
                for tx in sorted(set(xs)):
                    self.pad("v3", tx, lane, 160, 160)
                self.rect("m4", left-180, lane-180, right+180, lane+180)


class Adder(Layout):
    def __init__(self, wn=WN, links=LINKS):
        source, _ = add2.deck("tt", TOP, 680, 0, 0, boundary=True, links=links, tap_options={"wn": wn})
        name = TOP if links == LINKS else f"{TOP}_{links+3}"
        super().__init__(name, WIDTH, rows(links), source.splitlines())
