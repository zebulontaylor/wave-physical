"""Replay a mixed-height mask with two Magic spacing metrics and isolated HD controls."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from banks import boxes,project,reference
from geometry import BUILD, HERE, TECH, masters, parse
from hd import verify
from run import digest, magic


def explain(extra, parts, sizes, nets):
    """Locate marker boxes relative to the closest placed cell and contact cut."""
    cuts = [(name,layer,l,b,r,t) for name,(_,shapes) in nets.items()
            for layer,l,b,r,t in shapes if layer in ("mcon","via")]
    events = []
    for (rule,l,b,r,t),count in sorted(extra.items()):
        record = {"rule":rule,"box_nm":[l,b,r,t],"count":count}
        hits = [name for name,(cell,x,y,_) in parts.items()
                if 2*x<=l+r<2*(x+sizes[cell][0]) and 2*y<=b+t<2*(y+sizes[cell][1])]
        if hits:
            name, = hits
            record.update(instance=name,master=parts[name][0])
        # Measure from the closed marker to the nearest routed cut on
        # the affected layer. Proximity alone does not prove causation.
        if rule in ("li.3","li.c2","met1.2"):
            distance,net,layer = min((max(0,l-c,a-r)**2+max(0,b-d,z-t)**2,n,m)
                for n,m,a,z,c,d in cuts if rule=="met1.2" or m=="mcon")
            record.update(net=net,cut=layer,cut_gap_nm=round(distance**.5,4))
        events.append(record)
    return events


def replay(route,folder,top,work):
    verify()
    archive = folder/f"{top}.json"
    data = json.loads(archive.read_text())
    gds = folder/f"{top}.gds"
    if not data.get("registered_diagnostic") or data["design"]!=top:
        raise ValueError("Expected a registered mask diagnostic")
    metal = route/"routed.def"
    revision = data.get("contact_repair") or data.get("hole_fill")
    if revision:
        if digest(metal)!=revision["source_sha256"]:
            raise ValueError("Original route differs from the repair source")
        metal = folder/"routed.def"
    for path in (metal,route/"cells.lef",HERE/"hd.sha256",gds):
        if digest(path)!=data["sha256"][path.name]:
            raise ValueError(f"Changed {path.name}")
    shutil.copyfile(gds,work/gds.name)
    parts,_,nets,_ = parse(metal.read_text(),TECH.read_text())
    sizes,_ = masters((route/"cells.lef").read_text())
    cells = sorted(Path(line.split()[1]).stem for line in (HERE/"hd.sha256").read_text().splitlines()
                   if line.endswith(".gds"))
    records = {}
    for key in ("square","euclidean"):
        euclidean = key=="euclidean"
        patterns = reference(work/key,cells,euclidean=euclidean)
        expected = project(patterns,parts.values())
        magic(work,top,euclidean=euclidean,extract=False)
        log = (work/("euclidean.log" if euclidean else "magic.log")).read_text()
        warnings = [line for line in log.splitlines() if "Error while reading" in line]
        if ('DRC style is now "drc(full)"' not in log
                or len(warnings)!=data["drc"].get("magic_boundary_warnings",0)
                or any(not line.endswith(f"Warning:  Cell {top} boundary was redefined.") for line in warnings)):
            raise ValueError(f"Unexpected stream-in or DRC diagnostics in {key} replay")
        errors, = re.findall(r"^Total DRC errors found: (\d+)$",log,re.M)
        found = boxes(log)
        if int(errors) and not found:
            raise ValueError("No Magic box coordinates")
        extra = found-expected
        records[key] = dict(magic_errors=int(errors),listed_boxes=sum(found.values()),
                            matched=sum((found&expected).values()),missing=sum((expected-found).values()),
                            additional=Counter(v[0] for v in extra.elements()),
                            locations=explain(extra,parts,sizes,nets))
    square = records["square"]
    baseline = data["drc"]["hd_boxes"]
    if (square["magic_errors"]!=data["drc"]["magic"] or square["listed_boxes"]!=baseline["listed_boxes"]
            or square["matched"]!=baseline["exact_matches"] or square["additional"]!=baseline["additional"]):
        raise ValueError("Replayed coordinates differ from the original mask check")
    return dict(design=top,isolated_masters=cells,orientations=["N","FN","FS","S"],
                assembly_sha256=digest(archive),**records)


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route",type=Path)
    parser.add_argument("--name",help="override the GDS top from graph.json")
    parser.add_argument("--folder",type=Path,help="directory containing the assembly JSON and GDS")
    args = parser.parse_args()
    top = args.name or json.loads((args.route/"graph.json").read_text())["design"]
    if not re.fullmatch("[a-z][a-z0-9_]*",top):
        parser.error("Expected a lowercase GDS top")
    folder = args.folder or BUILD/"assembly"/top
    with TemporaryDirectory(dir="/dev/shm" if Path("/dev/shm").is_dir() else None) as tmp:
        result = replay(args.route,folder,top,Path(tmp))
    (folder/"access.json").write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    for metric in ("square","euclidean"):
        print(metric,result[metric]["magic_errors"],"error regions,",result[metric]["additional"],"extra boxes")
