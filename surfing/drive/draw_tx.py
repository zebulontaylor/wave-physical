"""Fold each extra transmitter inverter beside the original output stage."""
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing.drive.extract import verify
from surfing.layout import compare
from surfing.layout.cells import HEIGHT

BUILD = SURF.parent / "build/surfing/drive/transmitter"
NAME = "surf_tx_drive"


def draw():
    sys.path.insert(0, str(SURF / "layout"))
    from surfing.layout.support import Static

    c = Static(NAME, 25)
    c.inverter(920, 550, "d", "db")
    c.nand(2070, 1350, 1150, ("launch", "d"), "tb")
    c.nand(3680, 1350, 1150, ("launch", "db"), "fb")
    for index, pin in enumerate(("one", "one", "zero", "zero")):
        c.inverter(5290 + index*1610, 1600, "tb" if pin == "one" else "fb", pin)
    c.connect(dict(d=1490, launch=2030, db=2570, tb=3110, fb=3650, one=4520, zero=4520),
              dict(d=690, launch=2530, one=5750, zero=8970))
    return c


def check_tx(text):
    ref = compare.read("\n".join((SURF / source).read_text()
                                 for source in ("and.spice", "io/io.spice", "drive/tx.spice")))
    return verify(NAME, text, ref["drive_tx"][0], compare.flatten(ref, "drive_tx"))


def run():
    cell = draw()
    from surfing.layout import build as layout

    layout.reproduce(cell, BUILD)
    model, fingers, caps = check_tx((BUILD / f"{NAME}.spice").read_text())
    (BUILD / "tx_layout.spice").write_text(model)
    (BUILD / "tx.lef").write_text(layout.lef([cell]))
    row = dict(width_um=cell.width/1000, area_um2=cell.width*HEIGHT/1e6,
               fingers=fingers, capacitors=caps, drc_errors=0,
               geometry_sha256=sha256(cell.script().encode()).hexdigest(),
               sha256={name: layout.digest(BUILD / name) for name in ("tx_layout.spice", "tx.lef")})
    (BUILD / "tx_layout.json").write_text(json.dumps(row, indent=2)+"\n")
    print(row)


if __name__ == "__main__":
    run()
