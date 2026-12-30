"""Verify generated SKY130 metal 2 pins with a via on every signal simultaneously."""

from argparse import ArgumentParser
from collections import defaultdict
import json
from pathlib import Path
import re
import shutil
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]),str(HERE.parent/"assembly")]
from geometry import TECH, parse
from run import DECK, TECHFILE, command, digest, magic, tiled
from surfing.grouping.group import Placement


def sites(layout):
    points = {}
    for inst,(_,pins) in layout.graph["cells"].items():
        if layout.kind(inst).startswith(("sky130_","pad")):
            raise ValueError("Only generated masters support the via fixture")
        for pin in pins:
            key = inst+":"+pin
            x,y = layout.pin(key)
            if x%460!=230 or y%680!=340 or min(y%5440,5440-y%5440)<1020:
                raise ValueError(f"Off-track or edge patch at {key}")
            points[key] = (x,y)
    return points


def spacing(points):
    rows = defaultdict(list)
    for x,y in points.values():
        rows[y].append(x)
    horizontal = min((b-a-740 for row in rows.values() for a,b in
                      zip(sorted(row),sorted(row)[1:])),default=None)
    vertical = min((b-a-330 for a,b in zip(sorted(rows),sorted(rows)[1:])),default=None)
    if not rows or any(q is not None and q<300 for q in (horizontal,vertical)):
        raise ValueError("Simultaneous M3 access would violate 300 nm spacing")
    return dict(same_row_gap_nm=horizontal,inter_row_clearance_nm=vertical,
                min_rail_pitch_nm=min(min(y%5440,5440-y%5440) for y in rows))


def verify(route,placement,out):
    route = route.resolve()
    report = placement/(route.name+".json")
    original = placement/(route.name+".gds")
    data = json.loads(report.read_text())
    if data["scope"]!="cells_and_power_only" or data["magic_errors"]:
        raise ValueError("Expected a checked placement before signal routes")
    for path in (original,route/"graph.json",route/"placed.def",route/"cells.lef",TECH):
        name = "placement.gds" if path==original else path.name
        if digest(path)!=data["sha256"][name]:
            raise ValueError(f"Placement input changed: {name}")
    layout = Placement(route)
    points = sites(layout)
    stats = spacing(points)
    _,ports,nets,_ = parse((route/"placed.def").read_text(),TECH.read_text())
    others = {name:(layer,(l+r)//2,(b+t)//2) for name,(layer,l,b,r,t) in ports.items()}
    for power in ("VDD","VSS"):
        _,l,b,r,t = next(rect for rect in nets[power][1] if rect[0]=="met1")
        others[power] = ("met1",(l+r)//2,(b+t)//2)
    out.mkdir(parents=True,exist_ok=True)
    (out/"access.json").unlink(missing_ok=True)
    shutil.copyfile(original,out/"placement.gds")
    (out/"points.json").write_text(json.dumps(dict(signals=points,others=others),sort_keys=True)+"\n")
    command(["klayout","-b","-r",HERE/"fixture.py"],out,"fixture.log")
    magic(out,"access",extract=False)
    (out/"tiled.lydrc").write_text(tiled())
    command(["klayout","-b","-r","tiled.lydrc","-rd","input=access.gds","-rd","topcell=access",
             "-rd","output=access.lyrdb"],out,"klayout.log")
    log = (out/"magic.log").read_text()
    if ('DRC style is now "drc(full)"' not in log or "Error while reading" in log or
            re.findall(r"^Total DRC errors found: (\d+)$",log,re.M)!=["0"]):
        raise ValueError(f"Check {out/'magic.log'} for stream or DRC errors")
    db = ET.parse(out/"access.lyrdb")
    categories = len(db.findall("categories/category"))
    if not categories or db.find("items") is None or db.findall("items/item"):
        raise ValueError(f"Check {out/'access.lyrdb'} for KLayout markers")
    checks = json.loads((out/"readback.json").read_text())
    if (checks["signal_exits"]!=len(points) or checks["isolated_conductors"]!=
            data["conductors"]["isolated_signal_terminals"]+2):
        raise ValueError("Unread signal terminals")
    hashes = {p.name:digest(p) for p in (report,TECHFILE,DECK,out/"tiled.lydrc",
                                       out/"points.json",out/"access.gds")}
    result = dict(scope="isolated_m3_exits",design=data["design"],placements=data["placements"],
                  magic_errors=0,klayout_items=0,klayout_categories=categories,
                  sha256=data["sha256"]|hashes,**checks,**stats)
    (out/"access.json").write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    return result


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route",type=Path)
    parser.add_argument("placement",type=Path,help="output folder of assembly/placed.py --keep-gds")
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    print(verify(args.route,args.placement,args.out)["signal_exits"],"verified signal exits")
