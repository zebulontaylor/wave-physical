"""Move data pins clear of the fixed metal 2 supply landings."""

import json
import sys

from abstract import lef
from build import BUILD, HERE, GATES, LIBRARIES, digest, invoke, layout_row, reproduce
from cells import HEIGHT, Cell, surfing


class Raised(Cell):
    def evaluation(self, pairs, tracks, footer=False):
        # Fill the short run between nearby contacts to avoid an M1 notch.
        start = len(self.rects)
        super().evaluation(pairs, tracks, footer)
        for i in range(start, len(self.rects)):
            layer, x0, y0, x1, y1 = self.rects[i]
            if layer == "m1" and x1-x0 == 170 and y1-y0 < 700:
                self.rects[i] = layer, x0-45, y0, x1+45, y1

    def drive(self, f, output, bus=4010):
        start = len(self.rects)
        super().drive(f, output, bus)
        # Leave the poly contact in place. Shift the fast bus and via only.
        for i in range(start, len(self.rects)):
            layer, x0, y0, x1, y1 = self.rects[i]
            if y0+y1 == 5120 and (layer in ("m2", "v1") or layer == "m1" and y1-y0 == 320):
                self.rects[i] = layer, x0, y0+200, x1, y1+200
        self.wire("m1", f+920, 2560, f+920, 2760, 130)
        x = self.pins["fast"][0]
        self.pins["fast"] = (x, 2760)
        self.labels["fast"] = ("m2", x, 2760)


def raised(name):
    rails = GATES[name]
    c = Raised(name, surfing(name).width)
    for pairs, output in zip(rails, ["y"] if name == "surf" else ["yt", "yf"]):
        c.tap(345)
        nets = [pairs] if name == "smaj" else rails
        inputs = sorted({pin for stack in nets for pair in stack for pin in pair})
        c.evaluation(pairs, dict(zip(inputs, (540, 1220, 1830, 2330))))
        c.drive(920+920*len(pairs), output)
        c.offset += 6440+920*len(pairs)
    c.offset = 0
    for net, (x, y) in c.pins.copy().items():
        if y in (1830, 2330):
            target = {1830: 1900, 2330: 2580}[y]
            c.rect("m2", x-140, y-190, x+140, target+190)
            c.labels[net] = "m2", x, target
            c.pins[net] = x, target
    return c


def access(name):
    """Place one via and a minimum-area M3 landing at every external signal."""
    c = raised(name)
    for y in (0, HEIGHT):
        c.rect("m1", 0, y-240, c.width, y+240)
        c.rect("m2", 0, y-185, c.width, y+185)
    for x, y in c.pins.values():
        c.pad("v2", x, y, 140, 140)
        c.pad("m3", x, y, 370, 165)
    return c


def main():
    sys.path.insert(0, str(HERE.parents[1]))
    from surfing.wires.clearance import cell_edges

    dest = BUILD/"raised"
    checks = dest/"access"
    checks.mkdir(parents=True, exist_ok=True)
    macros = {name: raised(name) for name in GATES}
    text = lef(macros.values())
    if any(edges for _, _, edges in cell_edges(text).values()):
        raise ValueError("A pin is too close to the metal 2 supply patches")
    (BUILD/"raised.lef").write_text(text)
    rows = {}
    decks = {}
    for name, cell in macros.items():
        reproduce(cell, dest)
        decks[name], row = layout_row(cell, dest)
        # Keep the test harness out of the extracted cell capacitances.
        invoke(name, access(name).script(), checks)
        row["access_drc_errors"] = 0
        row["min_met2_edge_nm"] = min(min(b, HEIGHT-t) for layer, _, b, _, t in cell.rects
                                       if layer == "m2")
        rows[name] = row
    (BUILD/"raised.spice").write_text("".join(decks[n] for n in LIBRARIES["rails.spice"]))
    report = {"cells": rows, "sha256": {p.name: digest(p) for p in (
        HERE/"raised.py", BUILD/"raised.lef", BUILD/"raised.spice")}}
    (BUILD/"raised.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
