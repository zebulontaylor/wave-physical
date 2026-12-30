"""Compare Magic's reported HD rule coordinates with the same cells in isolation."""

from argparse import ArgumentParser
from collections import Counter,defaultdict
from itertools import product,groupby
from pathlib import Path
import json
import re

from geometry import BUILD, HD, HERE
from hd import verify,sites
from run import command,digest,magic

ORIENT = {"R0":"N","MX":"FS","MY":"FN","R180":"S"}


def boxes(log):
    """Magic lists boxes in units of 5 nm after scalegrid 1 2."""
    result = Counter()
    pattern = r"\{[^{}]+\(([^{}]+?)\)\} \{(\{[-\d ]+\}(?: \{[-\d ]+\})*)\}"
    for rule,events in re.findall(pattern,log):
        for event in re.findall(r"\{([-\d ]+)\}",events):
            result[(rule,*(int(v)*5 for v in event.split()))] += 1
    return result


def fixture(folder,cells,*,euclidean=False):
    folder.mkdir(parents=True,exist_ok=True)
    (folder/"cells.json").write_text(json.dumps(cells))
    command(["klayout","-b","-r",HERE/"bank_gds.py"],folder,"fixture.log")
    magic(folder,"banks",raw=True,euclidean=euclidean)
    log = (folder/"raw.log").read_text()
    count, = re.findall(r"Total DRC errors found: (\d+)",log)
    if int(count) and not boxes(log):
        raise ValueError("Missing Magic rule coordinates")
    return int(count),log


def reference(folder,masters,*,euclidean=False):
    # Reflect the masks before stream-in. Reflecting already-reported DRC
    # boxes would produce a different tiling at some jogs.
    pitch = 20000
    isolated = [(name,i*pitch,10000,o) for i,(name,o) in enumerate(
                product(masters,("N","FN","FS","S")))]
    _,ref = fixture(folder,isolated,euclidean=euclidean)
    patterns = defaultdict(Counter)
    for (rule,l,b,r,t),count in boxes(ref).items():
        # Isolated devices lack the shared taps of the complete rows.
        if rule.startswith(("LU.","nwell.")):
            continue
        master,x,y,o = isolated[l//pitch]
        patterns[master,o][rule,l-x,b-y,r-x,t-y] += count
    return patterns


def project(patterns,placements):
    expected = Counter()
    for master,x,y,o in placements:
        for (rule,l,b,r,t),count in patterns[master,o].items():
            expected[rule,l+x,b+y,r+x,t+y] += count
    return expected


def compare_boxes(folder,placements,log):
    patterns = reference(folder,[HD+"dlxtn_1",HD+"dfxtp_1"])
    expected = project(patterns,placements)
    found = boxes(log)
    def counts(items):
        return Counter(item[0] for item in items.elements())
    return {"listed_boxes":sum(found.values()), "exact_matches":sum((found&expected).values()),
            "by_rule":counts(found),"additional":counts(found-expected),
            "missing_from_assembly":counts(expected-found)}


def read_plan(path):
    """Keep only the HD band positions, dimensions and orientations."""
    graph = json.loads((path/"graph.json").read_text())
    locations = (path/"placement.tcl").read_text()
    floor = (path/"floorplan.tcl").read_text()
    start,count = re.search(r"dbRow_create .*? (\d+) \$y \$orient HORIZONTAL (\d+) 460",floor).groups()
    kinds = {n:k for n,k in graph["physical_kinds"].items() if k.startswith(HD)}
    parts = {n:(kinds[n],int(x),int(y),ORIENT[o]) for n,x,y,o in
             re.findall(r"^  (\w+) (\d+) (\d+) (\w+) FIRM$",locations,re.M) if n in kinds}
    if parts.keys()!=kinds.keys():
        raise ValueError("Incomplete HD placement")
    plan = {"start_nm":int(start),"sites":int(count),
            "width_sites":{k:graph["widths"][k] for k in sorted(set(kinds.values()))},
            "placements":list(parts.values())}
    # Generated floorplans can reserve full HD rows even if the clock
    # cells fit elsewhere. Those rows still need taps and filler cells.
    banks = re.search(r"foreach \{site height count\} \{([^}]+)\}",floor)
    if banks:
        y = int(re.search(r"^set y (\d+)$",floor,re.M)[1])
        rows = []
        for site,height,n in re.findall(r"(unithd|unithddbl) (\d+) (\d+)",banks[1]):
            end = y+int(n)*int(height)
            if site=="unithd":
                rows.extend(range(y,end,int(height)))
            y = end
        if sorted({p[2] for p in parts.values()})!=rows:
            plan["hd_rows_nm"] = rows
    return plan


def run(plan,folder):
    verify()
    spec = json.loads(plan.read_text())
    parts = spec["placements"]
    sizes = {k:(460*w,2720) for k,w in spec["width_sites"].items()}
    occupied = {cell[2] for cell in parts}
    ys = spec.get("hd_rows_nm",sorted(occupied))
    if not occupied.issubset(ys) or len(ys)%2:
        raise ValueError("Missing or unpaired register rows")
    left = spec["start_nm"]
    end = left+460*spec["sites"]
    rows = {y:(left,end,"N" if i%2==0 else "FS",2720) for i,y in enumerate(ys)}
    free = list(sites(rows,dict(enumerate(parts)),sizes))
    stats = []
    for i,y in enumerate(ys):
        if ys[i^1]!=y+(2720 if i%2==0 else -2720):
            raise ValueError("Expected paired HD rows")
        used = {u for master,x,v,o in parts if v==y for u in range(x,x+sizes[master][0],460)}
        runs = [len(list(interval))*460 for active,interval in
                groupby(x in used for x in range(left,end,460)) if active]
        taps = [x for m,x,v,o in free if "tapvp" in m and v in (y,ys[i^1])]
        stats.append({"y_nm":y,"longest_chain_nm":max(runs,default=0),"paired_well_taps":len(taps),
                      "max_x_to_tap_nm":max((min(abs(t-x) for t in taps) for x in used),default=0)})
    errors,log = fixture(folder,parts+free)
    result = {"rows":stats,"logic":len(parts),"fill":Counter(k for k,*_ in free),
              "magic_errors":errors,"box_comparison":compare_boxes(folder/"isolated",parts,log),
              "placement_sha256":digest(plan),"hd_files_sha256":digest(HERE/"hd.sha256")}
    (folder/"banks.json").write_text(json.dumps(result,sort_keys=True,indent=2)+"\n")
    return result


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--placement",type=Path,help="registered layout with placement.tcl")
    parser.add_argument("--out",type=Path,default=BUILD/"assembly/banks")
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    plan = HERE/"bank_sites.json"
    if args.placement:
        plan = args.out/"bank_sites.json"
        plan.write_text(json.dumps(read_plan(args.placement),sort_keys=True,indent=2)+"\n")
    report = run(plan,args.out)
    print(report["box_comparison"])
