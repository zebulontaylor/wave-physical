"""KLayout batch check of generated wells at pairs of horizontal cell edges."""

from itertools import product
from hashlib import sha256
import json
from pathlib import Path
import sys
import pya as db

sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry import master_gds, LIBRARY, FOLDED, FAMILY
from wells import bridge

RULES = {"nwell.1":840,"nwell.2a":1270,"difftap.8":180,"difftap.9":340}


def view(name):
    layout = db.Layout()
    layout.read(str(master_gds(name)))
    if layout.dbu!=.001:
        raise ValueError(f"Unexpected database units for {name}")
    cell = layout.cell(name)
    well = db.Region(cell.shapes(layout.layer(64,20))).merged()
    active = db.Region(cell.shapes(layout.layer(65,20))).merged()
    width = well.bbox().width()
    if width%460 or well.bbox().left!=0 or well.bbox().top!=5440:
        raise ValueError(f"Unexpected well extents for {name}")
    shape = db.Region(db.Box(0,0,width,5440))
    strip = db.Region(db.Box(0,2450,width,8430))
    return [strip,shape,well,active-well,active&well]


def move(cell,flip,origin):
    width = cell[1].bbox().width()
    t = db.Trans(db.Trans.M90 if flip else db.Trans.R0,origin+(width if flip else 0),0)
    return [r.transformed(t) for r in cell]


def check(left,right,a,b,gap):
    first = move(cells[left],a,0)
    second = move(cells[right],b,first[1].bbox().width()+gap)
    strips,occupied,well,nactive,pactive = [u+v for u,v in zip(first,second)]
    filled,metrics = bridge(strips,occupied,well,stepped=True)
    for rule,errors in (
            ("nwell.1",filled.width_check(RULES["nwell.1"])),
            ("nwell.2a",filled.isolated_check(RULES["nwell.2a"])),
            ("difftap.8",filled.enclosing_check(pactive,RULES["difftap.8"])),
            ("difftap.9",filled.separation_check(nactive,RULES["difftap.9"]))):
        if not errors.is_empty():
            raise ValueError(f"{left}/{right}, mirrors {a}/{b}, gap {gap} nm, {rule} {errors}")
    return bool(metrics["skipped_fingers_nm2"])


output = Path("pairs.json")
output.unlink(missing_ok=True)
if not FOLDED:
    raise ValueError("Select the generated folded library with ASSEMBLY_FOLDED")
inputs = [LIBRARY/key/f"{key}.json" for key in ("narrow","tight")]
names = sorted({master for p in inputs for master in json.loads(p.read_text())["cells"]})
cells = {name:view(name) for name in names}
report = {"masters":names,"gaps_nm":[0,460,920,1380],"rules_nm":RULES,"tested":0,"with_trim":0}
inputs.append(FOLDED/f"{FAMILY}.json")
report["inputs"] = {path.name:sha256(path.read_bytes()).hexdigest() for path in inputs}
for left,right,a,b,gap in product(names,names,(0,1),(0,1),report["gaps_nm"]):
    report["with_trim"] += check(left,right,a,b,gap)
    report["tested"] += 1
report["errors"] = 0
output.write_text(json.dumps(report,sort_keys=True,indent=2)+"\n")
