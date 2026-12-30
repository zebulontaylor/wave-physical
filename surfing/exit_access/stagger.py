"""Move generated M2 landings to neighboring M3 tracks under periodic power stripes."""

from argparse import ArgumentParser
from copy import deepcopy
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[1]))
from surfing.exit_access.tracks import blocked, M3, PHASES
from surfing.cell_shrink import fold
from abstract import collect


def landing(x,y):
    return x-140,y-190,x+140,y+190


def apart(box,other):
    l,b,r,t = box
    a,z,c,d = other
    return max(l-c,a-r,b-d,z-t)>=140


def candidate(cell,key,y):
    x,old = cell.pins[key]
    if not 1020<=y<=4420 or any(v==y and abs(x-u)<1040 for u,v in cell.pins.values()):
        return
    pad = landing(x,old)
    metal = {tuple(bounds) for layer,*bounds in cell.rects if layer=="m2"}
    owned = set(collect(metal,pad))
    stub = x-85,min(old,y)-85,x+85,max(old,y)+85
    added = {landing(x,y),stub}
    if any(not apart(a,b) for a in added for b in metal):
        return
    # Replacing a pin must preserve every existing route touching the old pad.
    new = (owned-{pad})|added
    if set(collect(new.copy(),landing(x,y)))!=new:
        return
    proposal = deepcopy(cell)
    proposal.rects.remove(("m2",*pad))
    for box in sorted(added):
        proposal.rect("m2",*box)
    proposal.pins[key] = x,y
    proposal.labels[key] = "m2",x,y
    return proposal


def optimize(cell):
    """Keep a move only when it removes trapped pin phases. Move each pad at most once."""
    before = current = blocked(cell.pins)
    edits = {}
    while current:
        choices = []
        for key,(x,y) in sorted(cell.pins.items()):
            if key in edits:
                continue
            for v in (y-M3,y+M3):
                trial = candidate(cell,key,v)
                if trial:
                    score = blocked(trial.pins)
                    if score<current:
                        choices.append((score,key,v,trial))
        if not choices:
            break
        current,key,v,trial = min(choices)
        edits[key] = [cell.pins[key],trial.pins[key]]
        cell = trial
    return cell,dict(before=before,after=current,moves=edits)


def build(path):
    path.mkdir(parents=True,exist_ok=True)
    fixture = path/"access"
    fixture.mkdir(exist_ok=True)
    source,tops = fold.generate.example("tight")
    schematic = path/"source.spice"
    schematic.write_text(source)
    baseline = HERE.parent/"cell_shrink/folded.json"
    frozen = json.loads(baseline.read_text())
    if fold.digest(schematic)!=frozen["schematic_sha256"]:
        raise ValueError("Source differs from folded schematic")
    cells,models,macros,records = [],[],[],{}
    for name in tops:
        pair,base,route = fold.synthesize(schematic,name)
        old = frozen["cells"][name]
        if json.loads(json.dumps(base.pins))!=old["pin_centres_nm"]:
            raise ValueError(f"Baseline changed at {name}")
        cell,changes = optimize(base)
        print(name,changes,flush=True)
        directions = fold.directions(pair)
        macros.append(fold.macro(cell,directions))
        cells.append(cell)
        fold.reproduce(cell,path)
        body,caps = fold.checked_deck(pair,(path/"readback"/f"{name}.spice").read_text())
        models.append(body)
        fold.invoke(name,fold.access(cell).script(),fixture)
        records[name] = dict(width_um=cell.width/1000,height_um=fold.HEIGHT/1000,
            area_um2=cell.width*fold.HEIGHT/1e6,ports=pair.ports,directions=directions,
            pin_centres_nm=cell.pins,incident_wire_ff=caps,access_phases=changes,
            drawn_fets=sum(map(len,pair.rows.values())),logical_fets=len(pair.devices),
            drc_errors=0,access_drc_errors=0,gds_roundtrip_match=True,mos_graph_match=True,
            tcl_sha256=fold.digest(path/f"{name}.tcl"))
    abutment = fold.generate.abut(cells,path)
    spice,lef = path/"stagger.spice",path/"stagger.lef"
    spice.write_text("".join(models))
    lef.write_text("VERSION 5.8 ;\n"+"".join(macros)+"END LIBRARY\n")
    report = dict(profile="stagger",phases=PHASES,cells=records,abutment=abutment,
                  schematic_sha256=fold.digest(schematic),tech_sha256=fold.digest(fold.TECH),
                  sha256={f.name:fold.digest(f) for f in (spice,lef,baseline)})
    (path/"stagger.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path)
    args = parser.parse_args()
    build(args.out.resolve())
