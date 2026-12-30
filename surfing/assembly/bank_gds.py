"""Flatten an HD placement or the orientation calibration cells for Magic."""

from pathlib import Path
import json
import sys
import pya

sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry import master_gds

db = pya.Layout()
db.dbu = .001
parts = json.loads(Path("cells.json").read_text())
for master in sorted({row[0] for row in parts}):
    db.read(str(master_gds(master)))
top = db.create_cell("banks")
for master,x,y,ori in parts:
    cell = db.cell(master)
    w = cell.bbox(db.layer(81,4)).width()
    code = dict(N=pya.Trans.R0,FN=pya.Trans.M90,FS=pya.Trans.M0,S=pya.Trans.R180)[ori]
    t = pya.Trans(code,x+(w if ori in ("FN","S") else 0),y+(2720 if ori in ("FS","S") else 0))
    top.insert(pya.CellInstArray(cell.cell_index(),t))
top.flatten(True)
for code in ((64,5),(64,59),(67,5),(68,5),(83,44),(236,0)):
    top.shapes(db.layer(*code)).clear()
db.write("raw.gds")
