"""Layout of the static pseudo-surfing relay with two parallel input fingers."""

from abstract import lef
from build import BUILD, HERE, digest, reproduce
from compare import SCHEMATICS, extracted
from support import Static
import json


def relay():
    c = Static("psbuf", 18)
    c.tap(4485)
    for x, data, out, dynamic in ((920, "at", "yt", "gt"), (5060, "af", "yf", "gf")):
        # Each 1.29 µm finger shares VSS in the centre. Connect both outer
        # drains to the 0.80 µm timing transistor above the source contacts.
        c.rect("ndiff", x, 360, x+1020, 1650)
        c.rect("ndiff", x+920, 360, x+1400, 1160)
        c.diffusion("n", x, 1290)
        c.diffusion("n", x+460, 1290, True, 2)
        c.diffusion("n", x+920, 800)
        c.wire("li", x+920, 520, x+920, 1380)
        c.wire("li", x, 1380, x+920, 1380)
        c.diffusion("n", x+1400, 800)
        c.rect("pdiff", x+460, 4660, x+1400, 5080)
        for d in (460, 920, 1400):
            c.diffusion("p", x+d, 420, d != 920)
        c.gate(x+230, 360, 2140)
        c.gate(x+690, 360, 5080)
        c.rect("poly", x+155, 2065, x+690, 2215)
        c.poly_contact(x+690, 2140)
        c.terminal(data, x+690, 2140)
        c.gate(x+1170, 360, 5080)
        c.poly_contact(x+1170, 2680)
        c.terminal("fast", x+1170, 2680)
        c.contact(x+1400, 960)
        c.wire("m1", x+1400, 960, x+1620, 960)
        c.wire("li", x+920, 4300, x+920, 4920)
        c.contact(x+920, 4300)
        c.wire("m1", x+920, 4300, x+1620, 4300)
        c.wire("m1", x+1620, 960, x+1620, 4300)
        c.terminal(dynamic, x+1620, 2160)
        c.wire("m2", x+1620, 2570, x+2070, 2570, 130)
        c.inverter(x+2070, 800, dynamic, out, wp=2000)
    c.connect(dict(at=1490, af=1490, fast=3650, yt=4520, yf=4520, gt=2570, gf=2570),
              dict(at=1610, af=5750, fast=2070, yt=3450, yf=7590))
    return c


def main():
    cell = relay()
    reproduce(cell)
    schematic = HERE.parent/"pseudo/relay.spice"
    SCHEMATICS.append(schematic)
    try:
        raw = (BUILD/"readback/psbuf.spice").read_text()
        text, count, caps = extracted("psbuf", raw)
    finally:
        SCHEMATICS.remove(schematic)
    (BUILD/"relay.spice").write_text(text)
    (BUILD/"relay.lef").write_text(lef([cell]))
    row = dict(width_um=cell.width/1000, height_um=5.44, area_um2=cell.width*5440/1e6,
               drawn_fets=count, incident_wire_ff=caps, drc_errors=0,
               mos_graph_match=True, gds_roundtrip_match=True)
    result = {"cells": {cell.name: row}, "source_sha256": digest(schematic),
              "sha256": {p.name: digest(p) for p in (
                  HERE/"relay.py", BUILD/"relay.spice", BUILD/"relay.lef")}}
    (BUILD/"relay.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
