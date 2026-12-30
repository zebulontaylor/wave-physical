"""Check diagonal metal 3 gaps between different DEF nets, in integer nm."""

from collections import defaultdict
from math import hypot


def corners(nets, layer="met3", rule=300):
    """Compare square and Euclidean clearance on every diagonal from nearby boxes."""
    bins = defaultdict(set)
    hits = []
    for net,(_,shapes) in sorted(nets.items()):
        for lay,x,y,r,t in shapes:
            if lay!=layer:
                continue
            near = set()
            item = (net,x,y,r,t)
            for i in range((x-rule)//2000, (r+rule)//2000+1):
                for j in range((y-rule)//2000, (t+rule)//2000+1):
                    near.update(bins[i,j])
                    bins[i,j].add(item)
            for other,l,b,u,v in near:
                if other==net:
                    continue
                dx,dy = max(l-r,x-u),max(b-t,y-v)
                if 0<dx<rule and 0<dy<rule:
                    hits.append({"boxes":[[other,l,b,u,v],list(item)],"dx_nm":dx,"dy_nm":dy,
                                 "euclidean_nm":round(hypot(dx,dy),4)})
    return sorted(hits,key=lambda hit:hit["boxes"])


def met3_rectangles(ports,nets):
    """All third-metal rectangles, including signal and supply via landings."""
    for layer,*box in ports.values():
        if layer=="met3":
            yield box
    for _,shapes in nets.values():
        for layer,*box in shapes:
            if layer=="met3":
                yield box


def audit(folder):
    """Repeat just the third-metal check with both Magic distance metrics."""
    from geometry import read
    from run import command,digest,MAGIC,TECHFILE
    from tempfile import TemporaryDirectory
    from pathlib import Path
    import re

    _,ports,nets,_ = read(folder)
    hits = corners(nets)
    lines = ["scalegrid 1 2","load conductor","drc off"]
    rectangles = list(met3_rectangles(ports,nets))
    for l,b,r,t in rectangles:
        lines.extend((f"box values {l}nm {b}nm {r}nm {t}nm","paint m3"))
    results = {"route":folder.name,"def_sha256":digest(folder/"routed.def"),
               "met3_rectangles":len(rectangles),"square_corner_pairs":len(hits),
               "closest_corner":min(hits,key=lambda item:item["euclidean_nm"],default=None)}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for method in ("square","euclidean"):
            check = ["drc style drc(full)", "drc euclidean "+("on" if method=="euclidean" else "off"),
                     "drc on","select top cell","drc check","drc catchup",
                     "drc count total","puts [drc listall why]","quit -noprompt"]
            (work/"check.tcl").write_text("\n".join(lines+check)+"\n")
            command([MAGIC,"-dnull","-noconsole","-T",TECHFILE,"check.tcl"],work,"check.log")
            log = (work/"check.log").read_text()
            total, = re.findall(r"^Total DRC errors found: (\d+)$",log,re.M)
            results[method+"_markers"] = int(total)
            if int(total) and "(met3.2)" not in log:
                raise ValueError("Unexpected nonspacing errors on metal 3")
    return results


if __name__ == "__main__":
    import json
    from geometry import BUILD, DEST
    results = [audit(BUILD/"compact_route"/profile) for profile in ("dot4_tight","cut2_tx2","cut2_guide")]
    DEST.mkdir(exist_ok=True,parents=True)
    (DEST/"corners.json").write_text(json.dumps(results,sort_keys=True,indent=2)+"\n")
    for row in results:
        print(row["route"],row["square_markers"],row["euclidean_markers"])
