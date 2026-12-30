"""KLayout batch script. Flatten routed metal onto the generated device masks."""

from collections import Counter,defaultdict
import json
from pathlib import Path
import sys
import pya

sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry import (read, masters, ownership, rows_in, supply_rows, row_contacts, master_gds, DEF_FILE,
                      HD, ROUTE, FOLDED, TOP, LAYERS)
from wells import bridge, close_corners

parts,ports,nets,counts = read()
sizes,pads = masters((ROUTE/"cells.lef").read_text())
owners = ownership(parts,nets)
source = (ROUTE/DEF_FILE).read_text()
rails = row_contacts(supply_rows(source,parts,sizes),nets)
rows = rows_in(source)
hd_rows = {y for y,(_,_,_,height) in rows.items() if height==2720}
extras = []
if hd_rows:
    from hd import sites, verify
    verify()
    extras = list(sites(rows,parts,sizes))
db = pya.Layout()
db.dbu = .001
pins = {}
layers = {name: db.layer(*code) for name,code in LAYERS.items()}
textlayers = {layer: db.layer(code[0],5) for layer,code in LAYERS.items() if layer.startswith("met")}
if hd_rows:
    textlayers["li1"] = db.layer(67,5)
for master in sorted({row[0] for row in parts.values()}):
    if master in pads:
        cell = db.create_cell(master)
        for name,(layer,*coords) in pads[master].items():
            box = pya.Box(*coords)
            cell.shapes(layers[layer]).insert(box)
            cell.shapes(textlayers[layer]).insert(pya.Text(name,pya.Trans(box.center())))
    else:
        db.read(str(master_gds(master)))
        cell = db.cell(master)
    if cell is None or db.dbu != .001:
        raise ValueError(f"Invalid GDS for {master}")
    if hd_rows and not master.startswith(HD):
        # The HD row admits only an 85 nm half-rail of local interconnect.
        # Trim custom supply overhangs before rebuilding the row rails below.
        w,h = sizes[master]
        shapes = cell.shapes(layers["li1"])
        cropped = pya.Region(shapes)&pya.Region(pya.Box(0,-85,w,h+85))
        shapes.clear()
        shapes.insert(cropped)
    labels = {}
    for layer,index in textlayers.items():
        for shape in cell.shapes(index).each():
            labels[shape.text.string] = layer,shape.text.trans.disp
    pins[master] = labels
top = db.create_cell(TOP)
terminals = defaultdict(list)
strips = pya.Region()
occupied = pya.Region()
for master in sorted(set(row[0] for row in extras)):
    db.read(str(master_gds(master)))
for master,x,y,ori in extras:
    t = pya.Trans(pya.Trans.M0 if ori=="FS" else pya.Trans.R0,x,y+(2720 if ori=="FS" else 0))
    top.insert(pya.CellInstArray(db.cell(master).cell_index(),t))
for name,(master,x,y,ori) in parts.items():
    w,h = sizes[master]
    code = dict(N=pya.Trans.R0,FN=pya.Trans.M90,FS=pya.Trans.M0,S=pya.Trans.R180)[ori]
    t = pya.Trans(code, x+(w if ori in ("FN","S") else 0),y+(h if ori in ("FS","S") else 0))
    cell = db.cell(master)
    top.insert(pya.CellInstArray(cell.cell_index(),t))
    if master not in pads and not master.startswith(HD):
        rail = y if ori in ("FS","S") else y+h
        strips.insert(pya.Box(x,rail-2990,x+w,rail+2990))
        occupied.insert(pya.Box(x,y,x+w,y+h))
    for pin,(layer,point) in pins[master].items():
        p = t.trans(pya.Point(point.x,point.y))
        terminals[owners[name,pin]].append((name,pin,layer,p.x,p.y))
for name,(layer,*coords) in ports.items():
    box = pya.Box(*coords)
    top.shapes(layers[layer]).insert(box)
    terminals[owners["PIN",name]].append(("PIN",name,layer,box.center().x,box.center().y))
if sum(map(len,terminals.values())) != len(owners):
    raise ValueError("Unplaced pin in DEF")
top.flatten(True)
for index in textlayers.values():
    top.shapes(index).clear()
if hd_rows:
    # Drop per-cell labels and outlines. Keep 81/4 to identify HD device rules.
    for code in ((64,5),(64,59),(83,44),(236,0)):
        top.shapes(db.layer(*code)).clear()
for net,(_,shapes) in nets.items():
    if DEF_FILE=="placed.def" and net not in ("VDD","VSS"):
        if shapes:
            raise ValueError(f"Unexpected signal routing on {net}")
        continue
    for layer,*coords in shapes:
        top.shapes(layers[layer]).insert(pya.Box(*coords))
    _,_,layer,x,y = terminals[net][0]
    top.shapes(textlayers[layer]).insert(pya.Text(net,pya.Trans(x,y)))
Path("terminals.json").write_text(json.dumps(terminals))
options = pya.SaveLayoutOptions()
options.gds2_write_timestamps = False
db.write("raw.gds",options)


def mask(layer,datatype):
    return pya.Region(top.shapes(db.layer(layer,datatype)))


def replace(layer,datatype,value):
    shapes = top.shapes(db.layer(layer,datatype))
    shapes.clear()
    shapes.insert(value)


# Vertical neighbours have independent rail contacts. Replace the contacts
# touched by each row boundary with a dedicated continuous supply strip.
cuts = mask(67,44)
remove = pya.Region()
grid = pya.Region()
for net in ("VSS","VDD"):
    for layer,l,b,r,t in nets[net][1]:
        if layer!="met1" or (net,l,b,r,t) not in rails:
            continue
        # Keep contacts on the site grid even if the M1 strap extends farther.
        _,l,b,r,t = rails.pop((net,l,b,r,t))
        y = (b+t)//2
        remove.insert(pya.Box(l,y-100,r,y+100))
        low = 85 if y-2720 in hd_rows else 165
        high = 85 if y in hd_rows else 165
        top.shapes(layers["li1"]).insert(pya.Box(l,y-low,r,y+high))
        for x in range(l+230,r,460):
            grid.insert(pya.Box(x-85,y-85,x+85,y+85))
if rails:
    raise ValueError(f"Missing followpins: {sorted(rails)}")
data = {"mcon_removed": (cuts&remove).size(), "mcon_added":grid.size()}
if hd_rows:
    data["hd_row_fill"] = Counter(master for master,*_ in extras)
replace(67,44,(cuts-remove)+grid)
active = mask(65,20)+mask(65,44)
well = mask(64,20)
joined,metrics = bridge(strips,occupied,well,stepped=bool(FOLDED or hd_rows))
if metrics:
    data["stepped_wells"] = metrics
if not (well-joined).is_empty() or not ((joined-well)&active).is_empty():
    raise ValueError("Well bridge crosses active silicon")
data["added_well_nm2"] = (joined-well).area()
replace(64,20,joined)
for i,j in (((93,44),(94,20)),((94,20),(93,44))):
    current = mask(*i)
    closed = current.sized(190,0,2).sized(-190,0,2).merged()
    if hd_rows:
        # The HD select extends 190 nm across VSS. Generated selects stop
        # 235 nm before VSS. Join matching implants across that 45 nm gap.
        joined_y = closed.sized(0,25,2).sized(0,-25,2).merged()
        data[f"hd_{i[0]}_bridge_nm2"] = (joined_y-closed).area()
        closed = joined_y
    if FOLDED:
        closed,count = close_corners(closed)
        data[f"diagonal_{i[0]}_bridges"] = count
    added = closed-current
    if not ((added & (active+mask(*j))).is_empty() and (current-closed).is_empty()):
        raise ValueError("Implant bridge crosses a device or the opposite mask")
    data[f"added_{i[0]}_nm2"] = added.area()
    replace(*i,closed)
db.write(TOP+".gds",options)
Path("abuts.json").write_text(json.dumps(data))
print(counts,data)
