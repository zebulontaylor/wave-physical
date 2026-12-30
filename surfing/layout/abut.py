"""KLayout batch script for an array of touching mirrored cells."""

import json
from pathlib import Path

import pya


db = pya.Layout()
db.dbu = .001
bounds = json.loads(Path("bounds.json").read_text())
for name in bounds:
    db.read(name+".gds")
top = db.create_cell("abut")
x = 0
for name, (w, h) in bounds.items():
    cell = db.cell(name)
    if cell is None or db.dbu != .001:
        raise ValueError(f"Unexpected GDS name or units for {name}")
    # Each pair shares a vertical boundary. The second row shares VDD.
    for tr, dx, dy in ((pya.Trans.R0, 0, 0), (pya.Trans.M90, 2*w, 0),
                       (pya.Trans.M0, 0, 2*h), (pya.Trans.R180, 2*w, 2*h)):
        top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans(tr, x+dx, dy)))
    x += 2*w
# The two facing left edges put like implant masks 130–150 nm apart.
# Merge those masks across empty field, retaining the drawn active areas.
top.flatten(True)
active = pya.Region(top.shapes(db.layer(65, 20))) + pya.Region(top.shapes(db.layer(65, 44)))
merged = {}
for index, peer in ((db.layer(93, 44), db.layer(94, 20)),
                    (db.layer(94, 20), db.layer(93, 44))):
    mask = pya.Region(top.shapes(index))
    closed = mask.sized(190, 0, 2).sized(-190, 0, 2).merged()
    added = closed-mask
    if not ((added & (active+pya.Region(top.shapes(peer)))).is_empty()
            and (mask-closed).is_empty()):
        raise ValueError("Implant bridge crosses a device or the opposite mask")
    merged[str(db.get_info(index))] = added.area()
    top.shapes(index).clear()
    top.shapes(index).insert(closed)
Path("implant_nm2.json").write_text(json.dumps(merged))
db.write("abut.gds")
