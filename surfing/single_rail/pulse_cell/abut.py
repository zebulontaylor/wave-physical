"""Check the mirrored HD pair after merging implant gaps across empty field."""

import json
from pathlib import Path

import pya

db = pya.Layout()
db.dbu = .001
db.read("pulse_relay.gds")
cell = db.cell("pulse_relay")
top = db.create_cell("abut")
w, h = json.loads(Path("bounds.json").read_text())["pulse_relay"]
for tr, dx, dy in ((pya.Trans.R0, 0, 0), (pya.Trans.M90, 2*w, 0),
                   (pya.Trans.M0, 0, 2*h), (pya.Trans.R180, 2*w, 2*h)):
    top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans(tr, dx, dy)))
top.flatten(True)
active = pya.Region(top.shapes(db.layer(65, 20))) + pya.Region(top.shapes(db.layer(65, 44)))
merged = {}
for index, peer in ((db.layer(93, 44), db.layer(94, 20)), (db.layer(94, 20), db.layer(93, 44))):
    mask = pya.Region(top.shapes(index))
    # Join facing taps across x and PMOS implants across the shared VDD rail.
    closed = mask.sized(190, 0, 2).sized(-190, 0, 2).merged()
    closed = closed.sized(0, 190, 2).sized(0, -190, 2).merged()
    added = closed-mask
    if not ((added & (active+pya.Region(top.shapes(peer)))).is_empty()
            and (mask-closed).is_empty()):
        raise ValueError("Implant bridge crosses a device or the opposite mask")
    merged[str(db.get_info(index))] = added.area()
    top.shapes(index).clear()
    top.shapes(index).insert(closed)
Path("implant_nm2.json").write_text(json.dumps(merged))
db.write("abut.gds")
