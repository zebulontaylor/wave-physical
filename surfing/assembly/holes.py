"""Close small enclosed holes in routed metal 2. Run in KLayout batch mode."""

from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re
import sys
import pya

sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry import LAYERS, ROUTE, TECH, TOP, parse, patch_metal, signal_body

MIN_AREA = 140_000  # nm², met2.7
OVERLAP = 70        # half the nominal M2 wire width
CUT_MARGIN = 140


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def source():
    folder = Path(os.environ["ASSEMBLY_FILL_FROM"])
    report = folder/(folder.name+".json")
    summary = json.loads(report.read_text())
    top = summary["design"]
    if top!=folder.name or "hole_fill" in summary or "compiled" not in summary:
        raise ValueError("Supply the original compiled assembly directory")
    if ("met2.7" not in summary["drc"].get("magic_rules",()) or
            "m2.7" not in summary["drc"].get("klayout_rules",())):
        raise ValueError("Expected a metal 2 hole flagged by both rule decks")
    if os.environ.get("ASSEMBLY_FILL_JOGS") and (
            "met3.2" not in summary["drc"].get("magic_rules",()) or
            not summary["drc"]["met3_square_corners"] or
            set(summary["drc"]["klayout_rules"])!={"m2.7"}):
        raise ValueError("Expected square metal 3 corners and only metal 2 holes in KLayout")
    gds = folder/(top+".gds")
    for file in (ROUTE/"graph.json",ROUTE/"routed.def",ROUTE/"cells.lef",ROUTE/"source.spice",gds):
        if digest(file)!=summary["sha256"][file.name]:
            raise ValueError(f"Modified baseline {file.name}")
    if any(summary["continuity"][k] for k in ("opens","shorts","missing")):
        raise ValueError("Repair requires a connected original design")
    return report,gds,top


def masks(gds,top):
    layout = pya.Layout()
    layout.read(str(gds))
    cell = layout.cell(top)
    if cell is None or layout.dbu!=.001 or any(cell.each_inst()):
        raise ValueError("Expected a flat assembly on a 1 nm grid")
    return layout,cell


def mask(view,code):
    layout,cell = view
    return pya.Region(cell.shapes(layout.layer(*code))).merged()


def rectangle(box):
    return [box.left,box.bottom,box.right,box.top]


def outline(points):
    return pya.Polygon([pya.Point(x,y) for x,y in points])


def candidates(original,text,nets):
    m2 = mask(original,LAYERS["met2"])
    cuts = mask(original,LAYERS["via"])+mask(original,LAYERS["via2"])
    hits = sorted((rectangle(p.bbox()),[[q.x,q.y] for q in p.each_point_hull()])
                  for p in m2.holes().each() if p.area()<MIN_AREA)
    edits = []
    for coords,vertices in hits:
        if any(c%5 for point in vertices for c in point):
            raise ValueError(f"Off-grid metal 2 hole {coords}")
        hole = pya.Box(*coords)
        patch = hole.enlarged(OVERLAP)
        inside = pya.Region(outline(vertices))
        outside = pya.Region(patch)
        # Keep the whole patch inside one metal component. For a stepped
        # void, the rest of the bounding box must already be solid metal.
        if (hole.area()>=MIN_AREA or not (inside&m2).is_empty()
                or not ((outside-inside)-m2).is_empty()
                or m2.interacting(outside).size()!=1):
            raise ValueError(f"Unsupported metal 2 hole {coords}")
        if not cuts.interacting(inside.sized(CUT_MARGIN)).is_empty():
            raise ValueError(f"Contact too close to metal 2 hole {coords}")
        owners = {net for net,(_,shapes) in nets.items() for layer,*bounds in shapes
                  if layer=="met2" and patch.overlaps(pya.Box(*bounds))}
        if len(owners)!=1 or owners.intersection(("VDD","VSS")):
            raise ValueError(f"Expected one routed signal around {coords}")
        net, = owners
        branch = signal_body(text,net).group(1)
        points = re.findall(r"(?:ROUTED|NEW) met2 \( (\d+) (\d+) \)",branch)
        anchors = sorted((int(x),int(y)) for x,y in points if patch.contains(pya.Point(int(x),int(y))))
        if not anchors:
            raise ValueError(f"No routed anchor at {coords}")
        edits.append(dict(net=net,hole_nm=coords,rect_nm=rectangle(patch),anchor_nm=list(anchors[0]),
                          added_nm2=inside.area()))
        if inside.area()!=hole.area():
            edits[-1]["outline_nm"] = vertices
    if not edits:
        raise ValueError("No subminimum metal 2 holes to fill")
    return edits


def prepare(original,gds,report):
    text = (ROUTE/"routed.def").read_text()
    tech = TECH.read_text()
    parts,ports,nets,counts = parse(text,tech)
    edits = candidates(original,text,nets)
    text = patch_metal(text,edits)
    for edit in edits:
        nets[edit["net"]][1].append(("met2",*edit["rect_nm"]))
        counts["patches"] += 1
    if parse(text,tech)!=(parts,ports,nets,counts):
        raise ValueError("DEF change exceeds the proposed patch list")
    extra = {}
    if os.environ.get("ASSEMBLY_FILL_JOGS"):
        from square import repair
        extra["filled_sha256"] = sha256(text.encode()).hexdigest()
        text,extra["jogs"] = repair(text,tech)
        if not extra["jogs"]:
            raise ValueError("No metal 3 jog to shift")
    dest = Path("routed.def")
    dest.write_text(text)
    data = dict(layer="met2",rule="met2.7",min_area_nm2=MIN_AREA,overlap_nm=OVERLAP,
                cut_margin_nm=CUT_MARGIN,edits=edits,source_sha256=digest(ROUTE/"routed.def"),
                original_gds_sha256=digest(gds),source_report_sha256=digest(report),
                repaired_sha256=digest(dest),**extra)
    Path("repairs.json").write_text(json.dumps(data,indent=2,sort_keys=True)+"\n")


def detail(original,fresh,edit):
    """Show the first repair at identical scale in the two flattened masks."""
    left,bottom,right,top = edit["hole_nm"]
    width,height = right-left,top-bottom
    x,y = (left+right)//2,(top+bottom)//2
    radius = max(width,height)+430
    window = pya.Region(pya.Box(x-radius,y-radius,x+radius,y+radius))
    scale = 194/radius
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" role="img" viewBox="0 0 900 550">',
           '<title>Metal 2 hole before and after the DEF repair</title>',
           '<rect width="900" height="550" fill="white"/>',
           '<g font-family="DejaVu Sans,sans-serif" fill="#17344A">',
           f'<text x="36" y="35" font-size="23" font-weight="bold">Metal 2 · {escape(edit["net"])}</text>',
           f'<text x="864" y="35" text-anchor="end" font-size="19">{width} × {height} nm void</text>']

    def loop(points):
        return "M"+" ".join(f"{p.x-x} {p.y-y}" for p in points)+"z"

    for i,(view,title) in enumerate(((original,"Original mask"),(fresh,"Filled mask"))):
        layout,cell = view
        center = 236+428*i
        svg += [f'<text x="{center}" y="72" text-anchor="middle" font-size="19">{title}</text>',
                f'<g transform="translate({center} 283) scale({scale} {-scale})">',
                f'<rect x="{-radius}" y="{-radius}" width="{2*radius}" height="{2*radius}" fill="#EDF3F6"/>']
        for key,color in (("met2","#206680"),("via","#F4C35F"),("via2","#F4C35F")):
            local = pya.Region(cell.shapes(layout.layer(*LAYERS[key])))&window
            for p in local.merged().each():
                path = loop(p.each_point_hull())+"".join(loop(p.each_point_hole(j)) for j in range(p.holes()))
                svg.append(f'<path d="{path}" fill="{color}" fill-rule="evenodd"/>')
        if i:
            if "outline_nm" in edit:
                contour = loop(outline(edit["outline_nm"]).each_point_hull())
                svg.append(f'<path d="{contour}" fill="#43C0A6"/>')
            else:
                svg.append(f'<rect x="{left-x}" y="{bottom-y}" width="{width}" height="{height}" fill="#43C0A6"/>')
        svg.append('</g>')
    for x0,color,title in ((42,"#206680","Original metal 2"),(285,"#F4C35F","Via cuts"),
                            (461,"#43C0A6",f'Added metal 2 · {edit["added_nm2"]/1e6:g} µm²')):
        svg += [f'<rect x="{x0}" y="502" width="17" height="17" fill="{color}"/>',
                f'<text x="{x0+25}" y="517" font-size="17">{title}</text>']
    Path("repair.svg").write_text("\n".join(svg+["</g></svg>",""]))


def third_metal(path):
    from corners import met3_rectangles
    _,ports,nets,_ = parse(path.read_text(),TECH.read_text())
    metal = pya.Region()
    for bounds in met3_rectangles(ports,nets):
        metal.insert(pya.Box(*bounds))
    return metal.merged()


def verify(original):
    fresh = masks(Path(TOP+".gds"),TOP)
    records = json.loads(Path("repairs.json").read_text())
    if digest(Path("routed.def"))!=records["repaired_sha256"]:
        raise ValueError("Modified DEF after preparing mask edits")
    added = pya.Region()
    for edit in records["edits"]:
        added.insert(outline(edit["outline_nm"]) if "outline_nm" in edit else pya.Box(*edit["hole_nm"]))
    if added.merged().area()!=sum(e["added_nm2"] for e in records["edits"]):
        raise ValueError("Overlapping proposed repairs")
    def codes(layout):
        return {(layer.layer,layer.datatype) for layer in layout.layer_infos()}
    if codes(original[0])!=codes(fresh[0]):
        raise ValueError("Changed layer inventory")
    for code in sorted(codes(original[0])):
        before,after = mask(original,code),mask(fresh,code)
        if code==LAYERS["met2"]:
            if not (before&added).is_empty():
                raise ValueError("Proposed fill covered existing metal")
            before = (before+added).merged()
            if any(p.area()<MIN_AREA for p in after.holes().each()):
                raise ValueError("Subminimum metal 2 hole remains")
        if code==LAYERS["met3"] and "jogs" in records:
            # The selected masters have no internal M3. Compare both
            # complete layers, including all power and signal via lands.
            if not (before^third_metal(ROUTE/"routed.def")).is_empty():
                raise ValueError("Original metal 3 differs from the route")
            before = third_metal(Path("routed.def"))
        if not (before^after).is_empty():
            raise ValueError(f"Unexpected mask difference on {code}")
    detail(original,fresh,records["edits"][0])
    print("Verified",len(codes(original[0])),"mask layers, added",added.area(),"nm²")


report,gds,top = source()
original = masks(gds,top)
if phase=="prepare":
    prepare(original,gds,report)
elif phase=="verify":
    verify(original)
else:
    raise ValueError("Expected prepare or verify")
