"""Expose the flat GDS extraction as a SPICE subcircuit or a shared-model include."""

from argparse import ArgumentParser
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT/"build/surfing"
sys.path.insert(0,str(ROOT))
from surfing.layout.deck import shared


def order(name):
    stem, suffix = re.fullmatch(r"([a-z_]+)([0-9]*)",name).groups()
    return stem,int(suffix or 0)


def bind(text, names, ports, top):
    """Keep each physical finger and nonzero capacitance. Name nets by the graph match."""
    ordered = sorted(ports,key=order)+["vdd","vss"]
    if len(set(ordered))!=len(ordered) or names["vss"]!="0":
        raise ValueError("Ambiguous top-level supplies")
    cards = []
    counts = {"mos":0,"coupling":0,"supply":0,"zero_omitted":0}
    totals = {"coupling":Decimal(0),"supply":Decimal(0)}
    for line in text.splitlines():
        if not line.strip() or line.startswith(("*",".subckt",".ends")):
            continue
        device,*fields = line.lower().split()
        if device.startswith("x"):
            n = 4
            counts["mos"] += 1
        elif device.startswith("c"):
            n = 2
            value = fields[2]
            if value in ("0","-0"):
                counts["zero_omitted"] += 1
                continue
            multiplier = {"p":1000,"f":1}[value[-1]]
            ff = Decimal(value[:-1])*multiplier
            if ff<=0 or len(fields)!=3:
                raise ValueError(f"Invalid capacitor {line}")
            group = "supply" if {"vdd","vss"} & set(fields[:2]) else "coupling"
            counts[group] += 1
            totals[group] += ff
        else:
            raise ValueError(f"Unsupported card {line}")
        nets = [names[p] for p in fields[:n]]
        cards.append((device[0].upper()+"layout_"+device[1:],nets,fields[n:]))

    def body(ground):
        return "".join(" ".join([inst,*(ground if n=="0" else n for n in nets),*opts])+"\n"
                       for inst,nets,opts in cards)
    module = " ".join([".subckt",top,*ordered])+"\n"+body("vss")+".ends\n"
    flat = shared(body("0"))
    return module,flat,{"ports":ordered,"cards":counts,"capacitance_ff":{k:float(v) for k,v in totals.items()}}


def export(folder):
    from check import compare
    from geometry import TOP,ROUTE,DEF_FILE
    from run import digest
    summary = json.loads((folder/f"{TOP}.json").read_text())
    if summary["design"]!=TOP or summary["capacitor_proxies"]["count"]:
        raise ValueError("Select an assembled design without capacitor placeholders")
    raw = folder/f"{TOP}.spice"
    for file in (ROUTE/DEF_FILE,ROUTE/"source.spice",raw,folder/f"{TOP}.gds"):
        if digest(file)!=summary["sha256"][file.name]:
            raise ValueError(f"Changed assembly input {file.name}")
    text = raw.read_text()
    result,names,ports = compare(text)
    if result!=summary["mos_graph"]:
        raise ValueError("Assembled devices differ from checked graph")
    module,flat,info = bind(text,names,ports,TOP)
    if info["cards"]["mos"]!=result["drawn_fets"] or compare(module)[0]!=result:
        raise ValueError("Ported netlist differs from extracted MOS graph")
    files = {f"{TOP}.ports.spice":module,"flat.inc":flat}
    for name,data in files.items():
        target = folder/name
        if not target.exists() or target.read_text()!=data:
            target.write_text(data)
    info["sha256"] = {name:digest(folder/name) for name in (raw.name,*files)}
    info["sha256"]["graph.json"] = digest(ROUTE/"graph.json")
    (folder/"export.json").write_text(json.dumps(info,sort_keys=True,indent=2)+"\n")
    return info


if __name__=="__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--route",type=Path,default=BUILD/"compact_route/dot4_padfree")
    parser.add_argument("--name",default="padfree",help="assembled GDS top name")
    parser.add_argument("--folder",type=Path,help="assembly output containing the summary and GDS")
    args = parser.parse_args()
    os.environ["ASSEMBLY_ROUTE"] = str(args.route.resolve())
    if not re.fullmatch("[a-z][a-z0-9_]*",args.name):
        parser.error("Expected a lowercase top name")
    os.environ["ASSEMBLY_TOP"] = args.name
    folder = args.folder or BUILD/"assembly"/args.name
    summary = json.loads((folder/f"{args.name}.json").read_text())
    revision = summary.get("hole_fill") or summary.get("corner_repair")
    if revision:
        from run import digest
        if digest(args.route/"routed.def")!=revision["source_sha256"]:
            raise ValueError("Original route differs from the repair source")
        os.environ["ASSEMBLY_REVISED_DEF"] = str((folder/"routed.def").resolve())
    if "cell_shrink/folded.spice" in summary["sha256"]:
        os.environ["ASSEMBLY_FAMILY"] = "folded"
    if "exit_access/stagger.spice" in summary["sha256"]:
        os.environ["ASSEMBLY_FAMILY"] = "stagger"
    if "boost_power/weak.spice" in summary["sha256"]:
        os.environ["ASSEMBLY_FAMILY"] = "weak"
    for family in ("trimmed","relay_and"):
        if f"relay_trim/{family}.spice" in summary["sha256"]:
            os.environ["ASSEMBLY_FAMILY"] = family
    print(export(folder)["cards"])
