"""Read the Manhattan route, pin and power records emitted by OpenROAD. Units are nm."""

from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
import os
import re

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT/"build/surfing"
DEST = BUILD/"assembly"
ROUTE = Path(os.environ.get("ASSEMBLY_ROUTE",BUILD/"compact_route/dot4_tight"))
DEF_FILE = os.environ.get("ASSEMBLY_REVISED_DEF") or (
    "placed.def" if os.environ.get("ASSEMBLY_PLACED") else "routed.def")
LIBRARY = Path(os.environ.get("ASSEMBLY_LIBRARY",BUILD/"compact_route/dot4_tight_cells"))
FOLDED = Path(os.environ["ASSEMBLY_FOLDED"]) if os.environ.get("ASSEMBLY_FOLDED") else None
FAMILY = os.environ.get("ASSEMBLY_FAMILY","folded" if FOLDED else "tight")
ARCHIVE = HERE.parent/{"folded":"cell_shrink","trimmed":"relay_trim","weak":"boost_power","stagger":"exit_access",
                      "relay_and":"relay_trim","tight":"autocell"}[FAMILY]
HD = "sky130_fd_sc_hd__"
HD_ROOT = BUILD/"assembly/hd"
TOP = os.environ.get("ASSEMBLY_TOP","dot4")
DESIGN = os.environ.get("ASSEMBLY_DESIGN",TOP)
TECH = Path(os.environ.get("SKY130HD",ROOT.parents[1]/"AccumulatorEvaluation/OpenROAD/test/sky130hd"))/"sky130hd.tlef"
LAYERS = {"li1": (67,20), "mcon": (67,44),
          **{f"met{i}": (67+i,20) for i in range(1,6)},
          **{"via"+(str(i) if i>1 else ""): (67+i,44) for i in range(1,5)}}


def master_gds(name):
    if name.startswith(HD):
        return HD_ROOT/f"{name}.gds"
    if FOLDED and (FOLDED/f"{name}.gds").is_file():
        return FOLDED/f"{name}.gds"
    # A generation directory can also contain experimental versions of
    # these masters. Only use families checked against the routed LEF.
    file, = (path for key in ("tight","narrow") if (path:=LIBRARY/key/(name+".gds")).is_file())
    return file


def nm(s):
    a = Decimal(s)*1000
    if int(a) != a:
        raise ValueError(f"Off-grid LEF dimension {s}")
    return int(a)


def sections(text, section):
    body = re.search(rf"^{section} (\d+) ;(.*?)^END {section}$", text, re.M|re.S)
    if body is None:
        raise ValueError(f"Missing DEF section {section}")
    rows = re.findall(r"^\s*- (\S+) (.*?);",body[2], re.M|re.S)
    if len(rows) != int(body[1]) or len({key for key,_ in rows})!=len(rows):
        raise ValueError(f"Unexpected row count in {section}")
    return rows


def technology(text):
    widths, vias = {}, {}
    for layer, body in re.findall(r"^LAYER (met\d|li1)\n(.*?)^END \1$", text, re.M|re.S):
        widths[layer] = nm(re.search(r"^  WIDTH (\S+) ;",body,re.M)[1])
    for name, body in re.findall(r"^VIA ([LM]\w+) DEFAULT\n(.*?)^END \1$",text,re.M|re.S):
        vias[name] = [(layer,*map(nm,box.split()))
                      for layer,box in re.findall(r"LAYER (\w+) ;\s+RECT ([^;]+);",body)]
        if len(vias[name]) != 3:
            raise ValueError(f"Unsupported via template {name}")
    return widths, vias


def cut_array(body):
    match = re.fullmatch(r"\+ VIARULE \w+ \+ CUTSIZE (\d+) (\d+) +\+ LAYERS (\w+) (\w+) (\w+) "
                         r"+\+ CUTSPACING (\d+) (\d+) +\+ ENCLOSURE (\d+) (\d+) (\d+) (\d+)"
                         r"(?: +\+ ROWCOL (\d+) (\d+))? *", body)
    if not match:
        raise ValueError(f"Unexpected array {body}")
    w,h,lo,via,hi,sx,sy,ex,ey,fx,fy,rows,cols = match.groups()
    w,h,sx,sy,ex,ey,fx,fy,rows,cols = map(int,(w,h,sx,sy,ex,ey,fx,fy,rows or 1,cols or 1))
    x0 = -(cols*w+(cols-1)*sx)//2
    y0 = -(rows*h+(rows-1)*sy)//2
    boxes = [(lo,x0-ex,y0-ey,-x0+ex,-y0+ey),(hi,x0-fx,y0-fy,-x0+fx,-y0+fy)]
    for row in range(rows):
        for col in range(cols):
            x,y = x0+col*(w+sx),y0+row*(h+sy)
            boxes.append((via,x,y,x+w,y+h))
    return boxes


def route_box(layer, p, q, width, default):
    """Apply DEF endpoint extensions in traversal order, including explicit zero."""
    x,y,*e = p.split()
    u,v,*f = q.split()
    x,y = int(x),int(y)
    u,v = x if u=="*" else int(u), y if v=="*" else int(v)
    lo,hi = int(e[0]) if e else default, int(f[0]) if f else default
    if (x,y) > (u,v):
        x,y,u,v,lo,hi = u,v,x,y,hi,lo
    if x == u:
        return layer,x-width//2,y-lo,x+width//2,v+hi
    if y == v:
        return layer,x-lo,y-width//2,u+hi,y+width//2
    raise ValueError("Diagonal route")


def paths(net, body, widths, vias, counts, wires=None):
    segments = re.split(r"\s+(?:\+ ROUTED|NEW) ",body)
    terminal = r"\( (\S+) (\S+) \)"
    connections = re.findall(terminal,segments[0])
    use = re.sub(terminal,"",segments[0]).strip()
    if not connections or use not in ("+ USE SIGNAL","+ USE POWER","+ USE GROUND"):
        raise ValueError(f"Unsupported DEF wiring on {net}")
    groups = []
    for path in segments[1:]:
        m = re.fullmatch(r"(met\d|li1)(?: (\d+) \+ SHAPE (?:FOLLOWPIN|STRIPE|DRCFILL))? "
                         r"\( ([^()]+) \) (.+)",path.strip())
        if not m:
            raise ValueError(f"{net} unsupported path {path}")
        layer,width,p,end = m.groups()
        size = int(width) if width else widths[layer]
        if end.startswith("(") and end.endswith(")"):
            groups.append(route_box(layer,p,end[2:-2],size,0 if width else size//2))
            if wires is not None:
                wires.append((net,*groups[-1]))
            counts["segments"] += 1
            continue
        x,y = map(int,p.split())
        if end.startswith("RECT ( ") and end.endswith(" )"):
            boxes = [(layer,*map(int,end[7:-2].split()))]
            counts["patches"] += 1
        else:
            boxes = vias[end]
            counts["vias"] += 1
        for lay,l,b,r,t in boxes:
            groups.append((lay,l+x,b+y,r+x,t+y))
    return connections,groups


def parse(text,technology_text,wires=None):
    if "UNITS DISTANCE MICRONS 1000 ;" not in text:
        raise ValueError("Expected 1 nm DEF units")
    widths,vias = technology(technology_text)
    vias.update({name:cut_array(b) for name,b in sections(text,"VIAS")})
    parts = {}
    for name,body in sections(text,"COMPONENTS"):
        m = re.fullmatch(r"(\S+) \+ (?:PLACED|FIXED) \( (\d+) (\d+) \) (N|FS|S|FN)",body.strip())
        if not m:
            raise ValueError(f"{name} placement {body}")
        parts[name] = (m[1],int(m[2]),int(m[3]),m[4])
    ports = {}
    for name,body in sections(text,"PINS"):
        m = re.fullmatch(rf"\+ NET {re.escape(name)} \+ DIRECTION (?:INPUT|OUTPUT) "
                         r"\+ USE SIGNAL\s+\+ PORT\s+"
                         r"\+ LAYER (met\d) \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)\s*"
                         r"\+ (?:PLACED|FIXED) \( (\d+) (\d+) \) N",body.strip())
        if not m:
            raise ValueError(f"Unexpected boundary pin {name}")
        l,b,r,t,x,y = map(int,m.groups()[1:])
        ports[name] = (m[1],x+l,y+b,x+r,y+t)
    counts = Counter()
    nets = {}
    for section in ("SPECIALNETS","NETS"):
        for name,b in sections(text,section):
            if name in nets:
                raise ValueError(f"Duplicate net {name}")
            nets[name] = paths(name,b,widths,vias,counts,wires)
    return parts,ports,nets,counts


def read(route=ROUTE,tech=TECH,wires=None):
    return parse((route/DEF_FILE).read_text(),tech.read_text(),wires)


def signal_body(text,net):
    """Locate one signal in NETS without matching a pin with the same name."""
    start = text.index("\nNETS ")
    stop = text.index("\nEND NETS",start)
    pattern = re.compile(rf"^\s*- {re.escape(net)} (.*?);",re.M|re.S)
    row, = pattern.finditer(text,start,stop)
    return row


def patch_metal(text,edits):
    """Append relative DEF rectangles using absolute coordinates from the mask check."""
    patches = defaultdict(list)
    for edit in edits:
        x,y = edit["anchor_nm"]
        rect = edit["rect_nm"]
        offset = " ".join(str(q-o) for q,o in zip(rect,(x,y,x,y)))
        patches[edit["net"]].append(f"\n      NEW met2 ( {x} {y} ) RECT ( {offset} )")
    for net,lines in patches.items():
        i = signal_body(text,net).end()-1
        text = text[:i].rstrip()+"".join(lines)+" "+text[i:]
    return text


def masters(lef):
    """Read only placement bounds and the explicitly synthetic pad shapes."""
    sizes, pads = {}, {}
    for name,body in re.findall(r"^MACRO (\w+)\n(.*?)^END \1$",lef,re.M|re.S):
        w,h = re.search(r"SIZE (\S+) BY (\S+) ;",body).groups()
        sizes[name] = nm(w), nm(h)
        if name.startswith("pad"):
            pads[name] = {}
            for pin,layer,rect in re.findall(r"PIN (\w+)\s+[^\n]+\s+[^\n]+\s+PORT\s+"
                                            r"LAYER (\w+) ;\s+RECT ([^;]+);",body):
                pads[name][pin] = (layer,*map(nm,rect.split()))
            if set(pads[name]) != {"vdd","vss","a"}:
                raise ValueError(f"Expected three ports on {name}")
    return sizes,pads


def ownership(parts,nets):
    result = {}
    for net,(endpoints,_) in nets.items():
        for instance,pin in endpoints:
            for ref in (parts if instance=="*" else [instance]):
                if instance=="*" and parts[ref][0].startswith(HD)!=(pin in ("VPWR","VGND")):
                    continue
                if (ref,pin) in result:
                    raise ValueError(f"Two nets on {ref}.{pin}")
                result[ref,pin] = net
    return result


def rows_in(text):
    rows = {}
    pattern = (r"^ROW \S+ (unithddbl|unithd) (\d+) (\d+) (N|FS) DO (\d+) "
               r"BY 1 STEP 460 0 ;$")
    for site,x,y,orient,count in re.findall(pattern,text,re.M):
        x,y = int(x),int(y)
        end = x+460*int(count)
        rows[y] = (x,end,orient,2720 if site=="unithd" else 5440)
    if len(rows)!=len(re.findall(r"^ROW ",text,re.M)):
        raise ValueError("Expected one supported row per Y coordinate")
    return rows


def supply_rows(text, parts, sizes):
    """Resolve full-width followpins from row boundaries and verify each placement."""
    rows = rows_in(text)
    rails = set()
    for y,(x,end,orient,h) in rows.items():
        for net,dy in (("VSS",0),("VDD",h)):
            centre = y+(dy if orient=="N" else h-dy)
            rails.add((net,x,centre-240,end,centre+240))
    if not rows or len(rails)!=len(rows)+1:
        raise ValueError("Expected aligned rows with alternating polarity")
    used = {}
    for name,(master,x,y,orient) in parts.items():
        start,end,row,h = rows[y]
        width,height = sizes[master]
        if (height!=h or width%460 or (x-start)%460 or x<start or x+width>end
                or (row=="N")!=(orient in ("N","FN"))):
            raise ValueError(f"Illegal site or rail orientation for {name}")
        for column in range(x,x+width,460):
            if (column,y) in used:
                raise ValueError(f"Overlapping placements at {column},{y}")
            used[column,y] = name
    return rails


def row_contacts(rails,nets):
    """Map each DEF rail to its sites, including any via land past the row."""
    contacts = {}
    for row in sorted(rails):
        net,x,b,end,t = row
        shapes = nets[net][1]
        spans = [(u,v) for layer,u,y,v,z in shapes if layer=="met1" and (y,z)==(b,t)]
        matches = [(u,v) for u,v in spans if u<=x and v>=end]
        if len(matches)!=1:
            raise ValueError(f"Expected one full-width followpin for {row}")
        l,r = matches[0]
        # A stripe can fall on the last site. Only allow an overhang
        # that terminates at the edge of its coincident M1 via landing.
        for limit,bound in ((l,x),(r,end)):
            if limit==bound:
                continue
            lands = [(u,v) for u,v in spans if limit in (u,v) and u<bound<v and v-u==1600]
            if len(lands)!=1:
                raise ValueError(f"Unexplained followpin extension to {limit} for {row}")
            start = lands[0][0]+85
            expected = {("via",u,b+165,u+150,t-165) for u in range(start,start+1600,320)}
            if not expected.issubset(shapes):
                raise ValueError(f"Missing M1 via array at {limit} for {row}")
        contacts[net,l,b,r,t] = row
    return contacts
