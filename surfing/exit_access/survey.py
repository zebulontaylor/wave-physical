"""Compare generated pin exits on fixed placements and inspect past routing failures."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]),str(HERE.parent/"assembly")]
from geometry import nm, parse
from surfing.compile_rc import score
from surfing.compile_route.spread import footprint, GRID
from surfing.exit_access.check import sites, spacing
from surfing.exit_access.tracks import options
from surfing.grouping.group import Placement, _geometry


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def signals(layout):
    points = sites(layout)
    nets = {name+":"+pin:net for name,(_,bindings) in layout.graph["cells"].items()
            for pin,net in bindings.items()}
    if nets.keys()!=points.keys():
        raise ValueError("Inconsistent signal pins")
    return {name:(x,y,nets[name]) for name,(x,y) in points.items()}


def stripe_centres(nets):
    stripes = set()
    for rail in ("VSS","VDD"):
        for layer,l,b,r,t in nets[rail][1]:
            if layer=="met4" and r-l==1600 and t-b>5440:
                stripes.add((l+r)//2)
    if not stripes:
        raise ValueError("Expected 1.6 µm M4 supply straps")
    return sorted(stripes)


def describe(layout,stripes,die):
    points = signals(layout)
    access = options(points,stripes,die)
    by_pin = Counter()
    for pin,count in access.items():
        if count==0:
            inst,port = pin.split(":")
            by_pin[layout.kind(inst)+":"+port] += 1
    estimates = score(layout)
    return dict(blocked=sum(by_pin.values()),one_way=sum(q==1 for q in access.values()),
                two_way=sum(q==2 for q in access.values()),blocked_by_pin=by_pin,
                estimated={k:round(estimates[k],6) for k in
                           ("wire_ff","length_um","peak_ff","max_res_ohm","max_pair_delta_ff")},
                **spacing({k:v[:2] for k,v in points.items()}))


def pins_and_obs(text):
    """Project every signal rectangle and internal obstruction on metal 2."""
    masters = {}
    for master,body in re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$",text,re.M|re.S):
        boxes = []
        for block in re.findall(r"\b(?:PIN \w+|OBS)\s+(.*?)\n +END\b",body,re.S):
            for section in block.split("LAYER met2")[1:]:
                for coords in re.findall(r"RECT (\S+) (\S+) (\S+) (\S+) ;",section.split("LAYER ")[0]):
                    boxes.append(tuple(map(nm,coords)))
        if not boxes:
            raise ValueError(f"No M2 shapes on {master}")
        masters[master] = boxes
    return masters


def lanes(blocked,layer,box):
    """Mark the straight through-tracks blocked by a fixed shape in each global routing bin."""
    pitch,half,spacing = {"met2":(460,70,140),"met4":(920,150,300)}[layer]
    l,b,r,t = box
    first = (l-half-spacing-pitch//2)//pitch+1
    for x in range(first*pitch+pitch//2,r+half+spacing,pitch):
        for y in range((b-spacing)//GRID,(t+spacing-1)//GRID+1):
            blocked[x//GRID,y,layer].add(x)


def tracks(x,layer):
    pitch = {"met2":460,"met4":920}[layer]
    return sum(x*GRID<=v<(x+1)*GRID for v in
               range(x*GRID//pitch*pitch+pitch//2,(x+1)*GRID,pitch))


def channels(layout,nets,library):
    blocked = defaultdict(set)
    for instance,(x,y,o) in layout.instances.items():
        master = layout.kind(instance)
        width,height,_ = layout.lef[master]
        for l,b,r,t in library[master]:
            if o in ("S","FN"):
                l,r = width-r,width-l
            if o in ("S","FS"):
                b,t = height-t,height-b
            lanes(blocked,"met2",(x+l,y+b,x+r,y+t))
    for net in ("VDD","VSS"):
        for layer,*coords in nets[net][1]:
            if layer in ("met2","met4"):
                lanes(blocked,layer,coords)
    return blocked


def violations(text):
    rows = re.findall(r"violation type: ([^\n]+)\n\s*srcs: ([^\n]+)\n\s*bbox = "
                      r"\(([.\d]+), ([.\d]+)\) - \(([.\d]+), ([.\d]+)\) on Layer (\w+)",text)
    if not rows or len(rows)!=text.count("violation type:"):
        raise ValueError("Unexpected DRT marker report")
    for rule,sources,x,y,r,t,layer in rows:
        yield dict(rule=rule,layer=layer,sources=sources.split(),bounds_nm=list(map(nm,(x,y,r,t))))


def marker_bins(markers):
    result = Counter()
    for item in markers:
        x,y,r,t = item["bounds_nm"]
        result[(x+r)//(2*GRID),(y+t)//(2*GRID)] += 1
    return result


def inspect(route,markers,alternate):
    manifest = json.loads((route/"inputs.json").read_text())
    for name in ("graph.json","cells.lef"):
        if digest(route/name)!=manifest[name]:
            raise ValueError(f"Changed placement input {name}")
    layout = Placement(route)
    if layout.graph["layout_sha256"]!=digest(HERE.parent/"cell_shrink/folded.lef"):
        raise ValueError("Expected the original folded arithmetic placement")
    text = (route/"placed.def").read_text()
    # The fixed power grid carries explicit widths and defines its cut arrays
    # in the DEF. Replaying these placements needs no external technology file.
    _,_,nets,_ = parse(text,"")
    if any(shapes for net,(_,shapes) in nets.items() if net not in ("VDD","VSS")):
        raise ValueError("Expected an unrouted placement with only power connected")
    die = int(re.search(r"^DIEAREA \( 0 0 \) \( (\d+) \d+ \) ;$",text,re.M)[1])
    stripes = stripe_centres(nets)
    library = pins_and_obs((route/"cells.lef").read_text())
    blocked = channels(layout,nets,library)
    pins = Counter((x//GRID,y//GRID) for x,y in sites(layout).values())
    load = Counter()
    for terms in layout.graph["nets"].values():
        if len(terms)>1:
            load.update(footprint([layout.pin(k) for k in terms]))
    windows = []
    for (x,y),hits in sorted(marker_bins(markers).items()):
        capacity = {layer:tracks(x,layer)-len(blocked[x,y,layer]) for layer in ("met2","met4")}
        windows.append(dict(tile=[x,y],original_markers=hits,pins=pins[x,y],
                            estimated_demand=round(load[x,y],4),clear_tracks=capacity))
    variant = deepcopy(layout)
    views = _geometry(alternate.read_text())
    if views.keys()!=_geometry((HERE.parent/"cell_shrink/folded.lef").read_text()).keys():
        raise ValueError("Expected exactly the five Folded arithmetic masters")
    for kind,shape in views.items():
        if kind in layout.lef:
            w,h,pads = layout.lef[kind]
            if shape[:2]!=(w,h) or pads.keys()!=shape[2].keys():
                raise ValueError("Alternate master changed size or pin list")
            variant.lef[kind] = shape
    hashes = {name:digest(route/name) for name in ("cells.lef","placed.def","graph.json")}
    return dict(placements=len(layout.instances),stripes_nm=stripes,reference_windows=windows,
                baseline=describe(layout,stripes,die),stagger=describe(variant,stripes,die),sha256=hashes)


def report(paths,markers,alternate):
    rows = list(violations(markers.read_text())) if markers else []
    technologies = {json.loads((p/"inputs.json").read_text())["sky130hd.tlef"] for p in paths}
    if len(technologies)!=1 or len({p.name for p in paths})!=len(paths):
        raise ValueError("Compare distinct placement names on one SKY130 technology")
    technology, = technologies
    return dict(grid_nm=GRID,reference_markers=rows,marker_sha256=digest(markers) if markers else None,
                alternate_sha256=digest(alternate),technology_sha256=technology,
                trials={p.name:inspect(p,rows,alternate) for p in paths})


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paths",type=Path,nargs="+")
    parser.add_argument("--markers",type=Path,help="optional DRT report for comparing fixed bins")
    parser.add_argument("--alternate",type=Path,default=HERE/"stagger.lef")
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    row = report(args.paths,args.markers,args.alternate)
    args.out.write_text(json.dumps(row,indent=2,sort_keys=True,allow_nan=False)+"\n")
    for kind,trial in row["trials"].items():
        print(kind,trial["baseline"]["blocked"],"to",trial["stagger"]["blocked"],"blocked exits")
