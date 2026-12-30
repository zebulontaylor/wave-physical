"""Check cells and power from placed.def before signal routes exist."""

from argparse import ArgumentParser
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

import compiled
from run import BUILD, HERE, TECHFILE, command, digest, magic, verify_inputs

POWER = {"VDD","VSS"}


def conductors(report, terminals, cells):
    """Every signal terminal must be isolated. Each rail must reach all cells."""
    states = report["signals"]
    if report["shorts"] or report["missing"] or report["terminals"]!=terminals:
        raise ValueError("Short, absent probe or incomplete placement")
    for name,net in states.items():
        if name in POWER:
            if net["pin_count"]!=cells or net["islands"]!=1:
                raise ValueError(f"Disconnected power net {name}")
        elif net["route_shapes"] or net["islands"]!=net["pin_count"]:
            raise ValueError(f"Unexpected signal metal connection on {name}")
    isolated = terminals-2*cells
    if not POWER.issubset(states) or report["distinct_conductors"]!=isolated+2:
        raise ValueError("Expected two supply nets and isolated signal terminals")
    return {"isolated_signal_terminals":isolated,"probes":report["probes"],
            "power":{k:states[k] for k in sorted(POWER)}}


def check(args,work):
    folder = args.route.resolve()
    graph = json.loads((folder/"graph.json").read_text())
    family = graph["profile"]
    if family not in compiled.LIBRARIES or graph["control_profile"]!="narrow":
        raise ValueError("Expected tight, folded, stagger or weak cells with narrow controls")
    if graph.get("topology")=="compiled":
        compiled.check_source(folder,graph)
    inputs = json.loads((folder/"inputs.json").read_text())
    for name in ("graph.json","source.spice","cells.lef"):
        if digest(folder/name)!=inputs[name]:
            raise ValueError(f"Changed placement source {name}")
    os.environ.update(ASSEMBLY_TOP="placement",ASSEMBLY_ROUTE=str(folder),ASSEMBLY_PLACED="1")
    compiled.setup(args,work,graph)
    from geometry import read, masters, TECH, ARCHIVE
    from check import design_bindings
    verify_inputs()
    parts,ports,nets,routes = read()
    bindings = design_bindings(graph,parts,ports,nets)
    kinds = Counter(row[0] for row in parts.values())
    if any(k.startswith("pad") for k in kinds) or kinds!=graph["counts"]:
        raise ValueError("Proxy or unexpected master in placement")
    sizes,_ = masters((folder/"cells.lef").read_text())
    area = sum(sizes[k][0]*sizes[k][1]*n for k,n in kinds.items())
    if area!=round(graph["cell_area_um2"]*1e6):
        raise ValueError("Placed area differs from physical graph")
    for script in ("assemble.py","continuity.py"):
        command(["klayout","-b","-r",HERE/script],work,script+".log")
    contacts = conductors(json.loads((work/"continuity.json").read_text()),len(bindings),len(parts))
    spacing = json.loads((work/"spacing.json").read_text())
    magic(work,"placement",extract=False)
    log = (work/"magic.log").read_text()
    errors, = re.findall(r"^Total DRC errors found: (\d+)$",log,re.M)
    if 'DRC style is now "drc(full)"' not in log or "Error while reading" in log:
        raise ValueError("Magic could not read and verify the complete placement")
    files = [folder/n for n in ("inputs.json","graph.json","source.spice","cells.lef","placed.def")]
    files.extend((TECH,TECHFILE,ARCHIVE/f"{family}.json",HERE.parent/"autocell/narrow.json",
                  work/"placement.gds",work/"continuity.json"))
    return dict(scope="cells_and_power_only",profile=family,design=graph["design"],masters=kinds,
                placements=len(parts),footprint_um2=area/1e6,ports=len(ports),power_routes=routes,
                assembly=json.loads((work/"abuts.json").read_text()),conductors=contacts,
                spacing=spacing,magic_errors=int(errors),sha256={p.name:digest(p) for p in files})


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route",type=Path,help="directory containing placed.def and graph.json")
    parser.add_argument("--library",type=Path)
    library = parser.add_mutually_exclusive_group()
    library.add_argument("--folded",type=Path)
    library.add_argument("--weak",type=Path)
    parser.add_argument("--regenerate",action="store_true")
    parser.add_argument("--out",type=Path,default=BUILD/"assembly/placed")
    parser.add_argument("--keep-gds",action="store_true",help="keep the unconnected mask layout")
    args = parser.parse_args()
    if args.regenerate and (args.library or args.folded or args.weak):
        parser.error("Use --regenerate without prebuilt views")
    args.out.mkdir(parents=True,exist_ok=True)
    dest = args.out/(args.route.resolve().name+".json")
    scratch = Path("/dev/shm")
    tmp = scratch if scratch.is_dir() and shutil.disk_usage(scratch).free>500_000_000 else None
    with TemporaryDirectory(dir=tmp,prefix="wavepipe_placed_") as td:
        folder = Path(td)
        try:
            result = check(args,folder)
        finally:
            if args.keep_gds and (folder/"placement.gds").exists():
                shutil.copyfile(folder/"placement.gds",dest.with_suffix(".gds"))
            for p in folder.glob("*.log"):
                shutil.copyfile(p,args.out/f"{dest.stem}.{p.name}")
    dest.write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    if result["magic_errors"] or any(v["below_gap"] or v.get("below_width") for v in result["spacing"].values()):
        raise SystemExit(f"Review placement-only design rules in {dest}")
    print(f"Checked cells and power only in {dest}")


if __name__=="__main__":
    main()
