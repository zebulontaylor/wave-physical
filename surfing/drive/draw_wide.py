"""Keep the original pin grid when delaying reset in a buffer or XOR."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing.drive.extract import check_neighbors, verify
from surfing.layout import compare
from surfing.layout.cells import Cell, GATES, HEIGHT, surfing

BUILD = SURF.parent / "build/surfing/drive/wide"
SCHEMATIC = SURF / "cells/width/width.spice"


class WideReset:
    def inverter_pair(self, x, wn1, wn2, pc1, pc2):
        if wn1 == 1000:
            return super().inverter_pair(x, wn1, wn2, pc1, pc2)
        # R3 charges the larger R4 gate through a narrow PMOS. Extend
        # the well locally to enclose R4's 2.5 um PMOS diffusion.
        self.rect("nwell", x+345, 2280, x+1830, HEIGHT)
        for kind, w1, w2, end, sign in (("n", 550, 1250, 360, 1), ("p", 420, 2500, HEIGHT-360, -1)):
            for left, w in ((x, w1), (x+690, w2)):
                y = end + sign*w
                self.rect(kind+"diff", left, min(end, y), left+690, max(end, y))
            self.diffusion(kind, x, w1)
            self.diffusion(kind, x+690, w1 if kind == "p" else w2, True)
            self.diffusion(kind, x+1380, w2)
        for dx, pc in ((345, pc1), (1035, pc2)):
            self.gate(x+dx, 360, HEIGHT-360)
            self.poly_contact(x+dx, pc)
        for dx in (0, 1380):
            self.wire("li", x+dx, 520, x+dx, HEIGHT-520)


def draw(raised=False, op="sbuf"):
    if raised:
        sys.path.insert(0, str(SURF / "layout"))
        from surfing.layout.raised import Raised, raised as original
        parent = Raised
    else:
        original, parent = surfing, Cell

    class Wide(WideReset, parent):
        pass

    base = original(op)
    cell = Wide("w" + op, base.width)
    tracks = {pin: y for pin, (_, y) in base.pins.items() if pin in ("af", "at", "bf", "bt")}
    if raised:
        # The last two contacts in raised.py use short M2 extensions to
        # reach their pin centres. Keep the vias on the original tracks.
        tracks = dict(zip(sorted(tracks), (540, 1220, 1830, 2330)))
    for pairs, pin in zip(GATES[op], ("yt", "yf"), strict=True):
        cell.tap(345)
        cell.evaluation(pairs, tracks)
        cell.drive(920 + 920*len(pairs), pin)
        cell.offset += base.width//2
    cell.offset = 0
    for pin in tracks:
        x, y = cell.pins[pin]
        target = base.pins[pin][1]
        if y != target:
            cell.rect("m2", x-140, y-190, x+140, target+190)
            cell.labels[pin] = "m2", x, target
            cell.pins[pin] = x, target
    if cell.pins != base.pins:
        raise ValueError(f"{op} pin positions changed")
    return cell


def check_wide(text, op="sbuf"):
    ref = compare.read("\n".join(p.read_text() for p in
                                (SURF / "and.spice", SURF / "cells/dual.spice", SCHEMATIC)))
    name = "w" + op
    return verify(name, text, ref[name][0], compare.flatten(ref, name))


def abutment(layout, dest, cell, reuse=False):
    from surfing.drive import draw_tx
    tx = draw_tx.draw()
    gds = f"{tx.name}.gds"
    if not reuse:
        copyfile(draw_tx.BUILD / gds, dest / gds)
    if layout.digest(draw_tx.BUILD / gds) != layout.digest(dest / gds):
        raise ValueError("transmitter layout changed")
    check = check_neighbors(layout, [cell, tx], reuse, dest)
    shapes = {}
    for c, folder in ((cell, dest), (tx, draw_tx.BUILD)):
        path = folder / f"{c.name}.tcl"
        if path.read_text() != c.script():
            raise ValueError(f"geometry changed for {c.name}")
        shapes[c.name] = layout.digest(path)
    check["geometry_sha256"] = shapes
    (dest / "abut.json").write_text(json.dumps(check, indent=2)+"\n")
    return check


def run(abut, raised, op):
    cell = draw(raised, op)
    name = cell.name
    dest = BUILD / "xor" if op == "sxor" else BUILD
    if raised:
        dest = dest / "raised"
    sys.path.insert(0, str(SURF / "layout"))
    from surfing.layout import build as layout

    layout.reproduce(cell, dest)
    model, fingers, caps = check_wide((dest / f"{name}.spice").read_text(), op)
    (dest / f"{name}_layout.spice").write_text(model)
    (dest / f"{name}.lef").write_text(layout.lef([cell]))
    original = SURF / "layout" / ("raised.lef" if raised else "cells.lef")
    from abstract import macro
    if macro(cell).replace(" "+name, " "+op) not in original.read_text():
        raise ValueError(f"{op} abstract changed")
    row = dict(width_um=cell.width/1000, area_um2=cell.width*HEIGHT/1e6,
               fingers=fingers, capacitors=caps, drc_errors=0,
               geometry_sha256=sha256(cell.script().encode()).hexdigest(),
               schematic_sha256=layout.digest(SCHEMATIC),
               library_sha256=layout.digest(dest / f"{name}_layout.spice"),
               lef_sha256=layout.digest(dest / f"{name}.lef"))
    (dest / f"{name}.json").write_text(json.dumps(row, indent=2)+"\n")
    print(row)
    if abut:
        print(abutment(layout, dest, cell))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--abut", action="store_true", help="also check against the GDS from draw_tx.py")
    parser.add_argument("--raised", action="store_true", help="use the raised pin grid")
    parser.add_argument("--xor", action="store_true", help="draw the XOR")
    options = parser.parse_args()
    run(options.abut, options.raised, "sxor" if options.xor else "sbuf")
