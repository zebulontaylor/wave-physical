"""KLayout batch check for simultaneous access to all generated signal pins."""

import json
from pathlib import Path
import sys

import pya

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"assembly"))
from geometry import LAYERS, TECH, technology

db = pya.Layout()
db.read("placement.gds")
cell = db.cell("placement")
if cell is None or db.dbu!=.001 or any(cell.each_inst()):
    raise ValueError("Expected a flat placement in nm")
cell.name = "access"
layers = {name:db.layer(*code) for name,code in LAYERS.items()}
via = {layer:rect for layer,*rect in technology(TECH.read_text())[1]["M2M3_PR"]}
if via!={"met2":[-140,-185,140,185],"via2":[-100,-100,100,100],"met3":[-165,-165,165,165]}:
    raise ValueError("Check the selected SKY130 via stack")
points = json.loads(Path("points.json").read_text())
pads = pya.Region()
for name,(x,y) in points["signals"].items():
    pads.insert(pya.Box(x-140,y-185,x+140,y+185))
    cell.shapes(layers["via2"]).insert(pya.Box(x-100,y-100,x+100,y+100))
    # An isolated via cap needs 0.24 um² of M3 before a wire can take it away.
    cell.shapes(layers["met3"]).insert(pya.Box(x-370,y-165,x+370,y+165))
if not (pads-pya.Region(cell.shapes(layers["met2"]))).is_empty():
    raise ValueError("A via would extend beyond the actual metal 2 pin")
options = pya.SaveLayoutOptions()
options.gds2_write_timestamps = False
db.write("access.gds",options)

replay = pya.Layout()
replay.read("access.gds")
cell = replay.cell("access")
extractor = pya.LayoutToNetlist(pya.RecursiveShapeIterator(replay,cell,[]))
net_layers = {name:extractor.make_polygon_layer(replay.layer(*code),name) for name,code in LAYERS.items()}
for mask in net_layers.values():
    extractor.connect(mask)
for l,cut,h in (("li1","mcon","met1"),("met1","via","met2"),("met2","via2","met3"),
                ("met3","via3","met4"),("met4","via4","met5")):
    extractor.connect(net_layers[l],net_layers[cut])
    extractor.connect(net_layers[cut],net_layers[h])
extractor.extract_netlist()


def identify(layer,x,y):
    net = extractor.probe_net(net_layers[layer],pya.Point(x,y))
    if net is None:
        raise ValueError(f"Missing conductor on {layer} at {x}, {y}")
    return net.cluster_id


owners = {}
for key,(layer,x,y) in points["others"].items():
    cluster = identify(layer,x,y)
    if cluster in owners:
        raise ValueError(f"Short between {key} and {owners[cluster]}")
    owners[cluster] = key
for key,(x,y) in points["signals"].items():
    cluster = identify("met2",x,y)
    if {identify("via2",x,y),identify("met3",x-350,y),identify("met3",x+350,y)}!={cluster}:
        raise ValueError(f"Missing via access at {key}")
    if cluster in owners:
        raise ValueError(f"Short between {key} and {owners[cluster]}")
    owners[cluster] = key

report = {"via":"M2M3_PR","m3_stub_nm":[740,330],"isolated_conductors":len(owners),
          "signal_exits":len(points["signals"]),"boundary_pins":len(points["others"])-2}
Path("readback.json").write_text(json.dumps(report,sort_keys=True,indent=2)+"\n")
