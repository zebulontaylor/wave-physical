"""Find HD contact landings that miss square clearance to a neighbouring pin or obstruction."""

from collections import defaultdict
from hashlib import sha256
import json
import re

from geometry import HD, TECH, nm, masters, ownership, parse, technology

GAPS = {"li1":170,"mcon":190,"met1":140,"met2":140,"via":170}
VIA = re.compile(r"(?:ROUTED|NEW) (li1|met1) \( (\d+) (\d+) \) ((?:L1M1|M1M2)_PR\w*)")
WIRE = re.compile(r"(?:ROUTED|NEW) met1 \( (\d+) (\d+) \) \( (\d+|\*) (\d+|\*) \)")


def distance(a,b):
    l,y,r,t = a
    u,v,s,w = b
    return max(l-s,u-r,y-w,v-t)


def outline(definition,x,y):
    return {layer:(x+l,y+b,x+r,y+t) for layer,l,b,r,t in definition}


def bins(layer,box,margin=0):
    l,b,r,t = box
    for x in range((l-margin)//2000,(r+margin)//2000+1):
        for y in range((b-margin)//2000,(t+margin)//2000+1):
            yield layer,x,y


class Index:
    def __init__(self):
        self.by_tile = defaultdict(set)

    def add(self,layer,box,owner,instance=""):
        if layer in GAPS:
            for key in bins(layer,box):
                self.by_tile[key].add((owner,instance,box))

    def near(self,layer,box):
        return {item for tile in bins(layer,box,GAPS[layer]) for item in self.by_tile.get(tile,())}

    def conflicts(self,layer,box,net,old=None):
        for owner,inst,other in sorted(self.near(layer,box)):
            if owner==net and (layer in ("li1","met1","met2") or other==old):
                continue
            gap = distance(box,other)
            if gap<GAPS[layer]:
                yield dict(instance=inst,layer=layer,obstacle_nm=other,gap_nm=gap)

    def covers(self,layer,box,net):
        """Allow a contact fully covered by the union of abutting pin rectangles."""
        l,b,r,t = box
        pads = [q for owner,_,q in self.near(layer,box) if owner==net]
        xs = sorted({l,r}|{u for p in pads for u in p[::2] if l<u<r})
        ys = sorted({b,t}|{u for p in pads for u in p[1::2] if b<u<t})
        return all(any(a<=x and y<=c and g<=u and v<=h for a,g,c,h in pads)
                   for x,y in zip(xs,xs[1:]) for u,v in zip(ys,ys[1:]))


def placed_hd(lef,parts,owners):
    """Transform HD obstructions and pin rectangles into die coordinates."""
    library = {}
    for name,body in re.findall(r"^MACRO (\w+)\n(.*?)^END \1$",lef,re.M|re.S):
        if name.startswith(HD):
            library[name] = []
            for block,section in re.findall(r"^  (PIN \w+|OBS)\s+(.*?)^  END(?: \w+)?$",body,re.M|re.S):
                pin = block.split()[-1] if block!="OBS" else None
                for layer,content in re.findall(r"LAYER (\w+) ;(.*?)(?=LAYER|$)",section,re.S):
                    if layer in GAPS:
                        for rect in re.findall(r"RECT ([^;]+);",content):
                            library[name].append((layer,pin,*map(nm,rect.split())))
    sizes,_ = masters(lef)
    fixed = Index()
    for instance,(name,x,y,orientation) in parts.items():
        if not name.startswith(HD):
            continue
        w,h = sizes[name]
        if not library[name]:
            raise ValueError(f"Missing HD shapes for {name}")
        for layer,pin,l,b,r,t in library[name]:
            if orientation in ("FN","S"):
                l,r = w-r,w-l
            if orientation in ("FS","S"):
                b,t = h-t,h-b
            net = owners[instance,pin] if pin else None
            fixed.add(layer,(x+l,y+b,x+r,y+t),net or "",instance)
    return fixed


def ends(body,p):
    for row in WIRE.finditer(body):
        x,y,u,v = row.groups()
        a,b = (int(x),int(y)),(int(x if u=="*" else u),int(y if v=="*" else v))
        if p in (a,b):
            yield row,a,b


def proposals(body,site,defs):
    """Try equivalent M1 pad orientations or slide a terminal contact along its M1 run."""
    layer,x,y,kind = site.groups()
    x,y = int(x),int(y)
    original = outline(defs[kind],x,y)
    if layer=="met1":
        for other in sorted(defs):
            if not other.startswith("M1M2_PR") or kind==other:
                continue
            fresh = outline(defs[other],x,y)
            if all(original[k]==fresh[k] for k in ("via","met2")):
                yield other,x,y,None,0
    runs = list(ends(body,(x,y)))
    if len(runs)!=1:
        return
    row,a,b = runs[0]
    length = sum(abs(i-j) for i,j in zip(a,b))
    for step in range(5,65,5):
        for amount in (-step,step):
            u,v = (x+amount,y) if a[1]==b[1] else (x,y+amount)
            c,d = [(u,v) if p==(x,y) else p for p in (a,b)]
            newlen = sum(abs(i-j) for i,j in zip(c,d))
            if newlen>0 and abs(newlen-length)==step:
                spec = f"{c[0]} {c[1]} ) ( {'*' if c[0]==d[0] else d[0]} {'*' if c[1]==d[1] else d[1]}"
                yield kind,u,v,(row.start(1),row.end(4),spec),newlen-length


def align(text,tech,lef):
    _,defs = technology(tech)
    parts,ports,nets,_ = parse(text,tech)
    fixed = placed_hd(lef,parts,ownership(parts,nets))
    routes = Index()
    for net,(_,shapes) in nets.items():
        for layer,*coords in shapes:
            routes.add(layer,tuple(coords),net)
    for net,(layer,*coords) in ports.items():
        routes.add(layer,tuple(coords),net)
    edits,misses,patches = [],[],[]
    offset = text.index("\nNETS ")
    for netrow in re.finditer(r"^\s*- (\w+) (.*?);",text[offset:],re.M|re.S):
        net,body = netrow.groups()
        base = offset+netrow.start(2)
        for via in VIA.finditer(body):
            layer,x,y,kind = via.groups()
            old = outline(defs[kind],int(x),int(y))
            conflicts = [q for metal in ("li1","met1") if metal in old
                         for q in fixed.conflicts(metal,old[metal],net)]
            if not conflicts:
                continue
            event = dict(net=net,conflicts=conflicts,original=[kind,int(x),int(y)])
            for alt,u,v,wire,delta in proposals(body,via,defs):
                new = outline(defs[alt],u,v)
                if layer=="li1" and not fixed.covers(layer,new[layer],net):
                    continue
                changed = [k for k in new if new[k]!=old[k]]
                if any(any(index.conflicts(k,new[k],net,old[k])) for k in changed for index in (fixed,routes)):
                    continue
                if wire:
                    patches.append((base+wire[0],base+wire[1],wire[2]))
                change = f"{u} {v} ) {alt}"
                extra = 0
                if layer=="met1" and wire:
                    # Explicitly bridge the old M2 endpoint to the new via
                    # centre. This stub must fit inside the new landing.
                    extra = abs(u-int(x))+abs(v-int(y))
                    if extra>60:
                        continue
                    change += f"\n      NEW met2 ( {x} {y} ) ( {'*' if u==int(x) else u} {'*' if v==int(y) else v} )"
                patches.append((base+via.start(2),base+via.end(4),change))
                for k in changed:
                    routes.add(k,new[k],net)
                edits.append(dict(event,revised=[alt,u,v],m1_delta_nm=delta,m2_delta_nm=extra,
                                  length_delta_nm=delta+extra))
                break
            else:
                misses.append(event)
    stop = len(text)
    for start,end,fragment in sorted(patches,reverse=True):
        if end>stop:
            raise ValueError("Contact edits share a wire")
        text = text[:start]+fragment+text[end:]
        stop = start
    return text,edits,misses


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def propose(route,original=None):
    """Prepare an independent DEF. Use an earlier checked fill only if its source matches."""
    path = route/"routed.def"
    info = dict(source_sha256=digest(path))
    if original:
        report = original/(original.name+".json")
        q = json.loads(report.read_text())
        if q["design"]!=original.name or not q.get("registered_diagnostic") or q.get("contact_repair"):
            raise ValueError("Select a prior registered mask check without contact edits")
        for name in ("graph.json","inputs.json","cells.lef","source.spice","results.json"):
            if q["sha256"][name]!=digest(route/name):
                raise ValueError(f"Changed contact-repair input {name}")
        if q["drc"]["klayout_items"] or any(q["continuity"][k] for k in ("missing","opens","shorts")):
            raise ValueError("Resolve other mask or connectivity errors before contact edits")
        if "hole_fill" in q:
            if q["hole_fill"]["source_sha256"]!=info["source_sha256"]:
                raise ValueError("Different original fill source")
            path = original/"routed.def"
        if digest(path)!=q["sha256"]["routed.def"]:
            raise ValueError("Changed DEF after assembly")
        info.update(source_report_sha256=digest(report),baseline_sha256=digest(path))
    lef = (route/"cells.lef").read_text()
    text,tech = path.read_text(),TECH.read_text()
    result,edits,misses = align(text,tech,lef)
    if misses:
        raise ValueError(f"No clear contact landing for {misses[0]}")
    if edits:
        before,after = parse(text,tech),parse(result,tech)
        modified = {row["net"] for row in edits}
        expected = before[3].copy()
        expected["segments"] += sum(bool(row["m2_delta_nm"]) for row in edits)
        if (before[:2]!=after[:2] or expected!=after[3] or before[2].keys()!=after[2].keys()
                or any(pins!=after[2][net][0] or (net not in modified and shapes!=after[2][net][1])
                       for net,(pins,shapes) in before[2].items())):
            raise ValueError("Unexpected change to DEF nets or geometry")
        if align(result,tech,lef)!=(result,[],[]):
            raise ValueError("Remaining contact conflict")
    info.update(edits=edits,repaired_sha256=sha256(result.encode()).hexdigest(),
                length_delta_nm=sum(row["length_delta_nm"] for row in edits))
    return result,info


def write(original,route,dest):
    result,info = propose(route,original)
    if not info["edits"]:
        raise ValueError("No HD contact conflict to repair")
    (dest/"routed.def").write_text(result)
    (dest/"repairs.json").write_text(json.dumps(info,indent=2,sort_keys=True)+"\n")


if __name__=="__main__":
    from argparse import ArgumentParser
    from pathlib import Path
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route",type=Path)
    args = parser.parse_args()
    print(json.dumps(propose(args.route)[1],indent=2,sort_keys=True))
