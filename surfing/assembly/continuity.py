"""Trace each DEF terminal and wire through the flattened GDS conductors."""

from collections import defaultdict
from pathlib import Path
import json
import pya
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry import LAYERS, read, TOP

db = pya.Layout()
db.read(TOP+".gds")
cell = db.cell(TOP)
extractor = pya.LayoutToNetlist(pya.RecursiveShapeIterator(db,cell,[]))
layers = {name:extractor.make_polygon_layer(db.layer(*code),name) for name,code in LAYERS.items()}
for region in layers.values():
    extractor.connect(region)
for i in range(67,72):
    lo,via,hi = (next(k for k,c in LAYERS.items() if c==code)
                 for code in ((i,20),(i,44),(i+1,20)))
    extractor.connect(layers[lo],layers[via])
    extractor.connect(layers[via],layers[hi])
extractor.extract_netlist()
terminals = json.loads(Path("terminals.json").read_text())
ids = defaultdict(set)
groups = defaultdict(set)
states = {}
missing = []
_,_,nets,_ = read()
points = 0
for name,(connections,geometry) in nets.items():
    probes = [(lay,x,y,ref+"."+pin) for ref,pin,lay,x,y in terminals[name]]
    probes += [(lay,(l+r)//2,(b+t)//2,"route") for lay,l,b,r,t in geometry]
    for lay,x,y,tag in probes:
        net = extractor.probe_net(layers[lay],pya.Point(x,y))
        points += 1
        if net is None:
            missing.append([name,lay,x,y,tag])
        else:
            groups[net.cluster_id].add(name)
            ids[name].add(net.cluster_id)
    states[name] = {"pin_count":len(terminals[name]),"route_shapes":len(geometry),"islands":len(ids[name])}
shorts = sorted(sorted(group) for group in groups.values() if len(group)>1)
opens = sorted(k for k in nets if len(ids[k])!=1)
data = dict(opens=opens,shorts=shorts,missing=missing,signals=states,probes=points,
            distinct_conductors=len(groups),terminals=sum(map(len,terminals.values())))
Path("continuity.json").write_text(json.dumps(data,sort_keys=True,indent=2)+"\n")
print("Opens",len(opens),opens[:3],"shorts",len(shorts),shorts[:3],"missing",len(missing),missing[:3])

# Report edge pairs at the design-rule threshold and one 5 nm grid step above it.
rules = dict(li1=(170,170), mcon=(0,190),
             met1=(140,140), via=(0,170), met2=(140,140), via2=(0,200),
             met3=(300,300), via3=(0,200), met4=(300,300), via4=(0,800), met5=(1600,1600))
checks = {}
for name,(width,gap) in rules.items():
    mask = pya.Region(cell.shapes(db.layer(*LAYERS[name]))).merged()
    checks[name] = dict(polygons=mask.size(),min_area_nm2=min((p.area() for p in mask.each()),default=None),
                        gap_nm=gap,below_gap=mask.space_check(gap).size(),
                        below_gap_plus_5=mask.space_check(gap+5).size())
    if width:
        checks[name].update(width_nm=width,below_width=mask.width_check(width).size())
Path("spacing.json").write_text(json.dumps(checks,sort_keys=True,indent=2)+"\n")
