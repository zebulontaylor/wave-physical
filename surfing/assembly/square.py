"""Move short metal-3 jogs away from square-distance violations in a separate DEF."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil

from geometry import BUILD, TECH, parse, signal_body, technology
from corners import corners

SEGMENT = re.compile(r"(?:ROUTED|NEW) met3 \( (\d+) (\d+) \) \( (\d+|\*) (\d+|\*) \)")
GAP = 300


@dataclass(frozen=True)
class Wire:
    start: int
    end: int
    p: tuple
    q: tuple

    @property
    def normal(self):
        return int(self.p[1]==self.q[1])

    @property
    def length(self):
        return abs(self.p[1-self.normal]-self.q[1-self.normal])

    @property
    def box(self):
        x,y = self.p
        r,t = self.q
        return "met3",min(x,r)-150,min(y,t)-150,max(x,r)+150,max(y,t)+150

    def move(self, changes):
        return replace(self,p=changes.get(self.p,self.p),q=changes.get(self.q,self.q))

    def render(self):
        x,y = self.p
        r,t = self.q
        return f"{x} {y} ) ( {'*' if x==r else r} {'*' if y==t else t}"


def wires(source, name):
    body = signal_body(source,name)
    rows = []
    for row in SEGMENT.finditer(source,body.start(),body.end()):
        x,y,u,v = row.groups()
        p = int(x),int(y)
        q = int(x if u=="*" else u),int(y if v=="*" else v)
        if p!=q:
            rows.append(Wire(row.start(1),row.end(4),p,q))
    return rows


def candidates(source, hits):
    """Only translate an unbranched bend between two opposing straight runs."""
    sites = defaultdict(set)
    for hit in hits:
        for name,*coords in hit["boxes"]:
            sites[name].add(("met3",*coords))
    for name,targets in sorted(sites.items()):
        if name in ("VDD","VSS"):
            continue
        rows = wires(source,name)
        incident = defaultdict(set)
        for r in rows:
            incident[r.p].add(r)
            incident[r.q].add(r)
        for mid in rows:
            if any(len(incident[p])!=2 for p in (mid.p,mid.q)):
                continue
            first,last = [next(iter(incident[p]-{mid})) for p in (mid.p,mid.q)]
            before = (first,mid,last)
            if first.normal==mid.normal or last.normal==mid.normal:
                continue
            if not targets.intersection(w.box for w in before):
                continue
            face = mid.normal
            for delta in sorted({s*(GAP-h["dy_nm" if face else "dx_nm"])
                                 for h in hits for s in (-1,1)},key=lambda n:(abs(n),n)):
                if delta%5 or abs(delta)>150:
                    continue
                dx,dy = (0,delta) if face else (delta,0)
                moves = {p:(p[0]+dx,p[1]+dy) for p in (mid.p,mid.q)}
                after = tuple(r.move(moves) for r in before)
                if min(w.length for w in after)<=0 or (sum(w.length for w in before)!=
                                                         sum(w.length for w in after)):
                    continue
                yield (abs(delta),name,mid.start,delta),before,after


def distance(a,b):
    _,l,y,r,t = a
    _,ll,yy,rr,tt = b
    return max(ll-r,l-rr,yy-t,y-tt)


def legal(nets,ports,name,before,after):
    # All other wires, patches, via landings and top-level pins are obstacles.
    # On the edited net every contact must remain on its original segment.
    old = [w.box for w in before]
    new = [w.box for w in after]
    fixed = Counter(b for b in nets[name][1] if b[0]=="met3")
    fixed.subtract(old)
    if any(count<0 for count in fixed.values()):
        raise ValueError("Unexpected DEF extensions on the proposed bend")
    for pin,box in ports.items():
        if pin==name and box[0]=="met3":
            fixed[box]+=1
    for shape in fixed.elements():
        for a,b in zip(old,new):
            if (distance(a,shape)<=0)!=(distance(b,shape)<=0):
                return False
    foreign = (shape for other,(_,shapes) in nets.items() if other!=name
               for shape in shapes if shape[0]=="met3")
    pins = [box for pin,box in ports.items() if pin!=name and box[0]=="met3"]
    return all(distance(item,box)>=GAP for item in [*foreign,*pins] for box in new)


def repair(source,tech):
    if technology(tech)[0]["met3"]!=300:
        raise ValueError("Expected the SKY130HD 300 nm default met3 width")
    report = []
    while True:
        _,ports,nets,_ = parse(source,tech)
        hits = corners(nets)
        if not hits:
            return source,report
        if any(h["euclidean_nm"]<GAP for h in hits):
            raise ValueError("Input has a Euclidean violation")
        for (_,name,_,delta),before,after in sorted(candidates(source,hits),key=lambda p:p[0]):
            if legal(nets,ports,name,before,after):
                break
        else:
            raise ValueError(f"No unbranched equal-length jog can clear {hits[0]}")
        for r in sorted(after,key=lambda item:-item.start):
            source = source[:r.start]+r.render()+source[r.end:]
        if len(corners(parse(source,tech)[2]))>=len(hits):
            raise ValueError(f"Edit of {name} did not reduce diagonal conflicts")
        report.append({"net":name,"axis":"xy"[before[1].normal],"shift_nm":delta,
                       "from":[before[1].p,before[1].q],"to":[after[1].p,after[1].q],
                       "before_nm":sum(w.length for w in before),
                       "after_nm":sum(w.length for w in after)})


def write(route,dest,*,assembly=False):
    if (route/"routed.def").resolve()==(dest/"routed.def").resolve():
        raise ValueError("Select a separate destination")
    old = (route/"routed.def").read_text()
    new,edits = repair(old,TECH.read_text())
    info = {"route":route.name,"source_sha256":sha256(old.encode()).hexdigest(),
            "repaired_sha256":sha256(new.encode()).hexdigest(),"edits":edits}
    dest.mkdir(parents=True,exist_ok=True)
    if assembly:
        # The old SPEF describes the previous wire geometry.
        for name in ("cells.lef","source.spice","graph.json","inputs.json"):
            shutil.copyfile(route/name,dest/name)
    (dest/"routed.def").write_text(new)
    (dest/"repairs.json").write_text(json.dumps(info,sort_keys=True,indent=2)+"\n")
    return info


def from_report(original,route,dest):
    """Bind equal-length edits to a completed square-only compiler diagnostic."""
    path = original/(original.name+".json")
    diagnostic = json.loads(path.read_text())
    drc = diagnostic["drc"]
    if (diagnostic["design"]!=original.name or "compiled" not in diagnostic or
            "corner_repair" in diagnostic or drc.get("magic_rules")!=["met3.2"] or
            drc.get("euclidean")!=0 or drc["klayout_items"] or not drc["met3_square_corners"]):
        raise ValueError("Expected isolated square-distance met3.2 markers on the original assembly")
    for name in ("routed.def","graph.json","cells.lef","source.spice","results.json","inputs.json"):
        if sha256((route/name).read_bytes()).hexdigest()!=diagnostic["sha256"][name]:
            raise ValueError(f"Route input differs from original diagnostic: {name}")
    info = write(route,dest)
    if not info["edits"]:
        raise ValueError("No metal 3 jog to shift")


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route",type=Path)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--assembly",action="store_true",help="include inputs for mask readback")
    args = parser.parse_args()
    print(write(args.route,args.out or BUILD/"square"/args.route.name,assembly=args.assembly))
