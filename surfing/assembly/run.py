"""Assemble SKY130A cell masks and wires and compare them with the routed netlist."""

from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[1]/"build/surfing"
LAYOUT = BUILD/"layout"
MAGIC = LAYOUT/"tools/bin/magic"
TECHFILE = LAYOUT/"pdk/sky130A.tech"
DECK = LAYOUT/"pdk/sky130.lydrc"


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def command(args, work, log):
    print("Running", *args, flush=True)
    with (work/log).open("w") as stream:
        env = dict(os.environ, HOME=str(LAYOUT)) if args[0] == MAGIC else os.environ
        subprocess.run(args, cwd=work, check=True, stdout=stream, stderr=subprocess.STDOUT, env=env)


def magic(work, top, *, raw=False, euclidean=False, extract=True):
    name = "raw" if raw else "euclidean" if euclidean else "magic"
    source = "raw" if raw else top
    script = ["scalegrid 1 2", "drc off", f"gds read {source}.gds", f"load {top}",
              "drc style drc(full)", "drc on", "select top cell", "drc check",
              "drc catchup", "drc count total", "puts [drc listall why]"]
    if euclidean:
        script.insert(script.index("drc on"),"drc euclidean on")
    if extract and not raw and not euclidean:
        script += ["extract all", "ext2spice lvs", "ext2spice scale off",
                   "ext2spice cthresh 0", "ext2spice"]
    (work/f"{name}.tcl").write_text("\n".join(script+["quit -noprompt",""]))
    command([MAGIC,"-dnull","-noconsole","-T",TECHFILE,f"{name}.tcl"],work,f"{name}.log")


def tiled():
    """Run the same rule expressions on flat tiles with a 6 µm border."""
    deck = DECK.read_text()
    for old,new in (("tiles(1000.um)","tiles(32.um)"), ("tile_borders(1.um)","tile_borders(6.um)"),
                    ("\ndeep\n","\n# flat assembly\n")):
        if deck.count(old)!=1:
            raise ValueError(f"Expected one {old!r} in {DECK}")
        deck = deck.replace(old,new)
    return deck


def verify_inputs():
    from geometry import LIBRARY, ROUTE, TECH, FOLDED, FAMILY, ARCHIVE, masters, HD
    inputs = json.loads((ROUTE/"inputs.json").read_text())
    if digest(TECH)!=inputs["sky130hd.tlef"] or digest(ROUTE/"cells.lef")!=inputs["cells.lef"]:
        raise ValueError("Route and technology inputs differ")
    sources = [(key,LIBRARY/key,HERE.parent/"autocell") for key in ("tight","narrow")]
    if FOLDED:
        sources.append((FAMILY,FOLDED,ARCHIVE))
    expected = {}
    for key,folder,archive in sources:
        evidence = json.loads((folder/f"{key}.json").read_text())
        if folder==FOLDED:
            rows = set(evidence["cells"])
            expected_rows = set(json.loads((LIBRARY/"tight/tight.json").read_text())["cells"])
            selected = {n for n in expected if (folder/f"{n}.gds").is_file()}
            if rows!=expected_rows or selected!=expected_rows:
                raise ValueError("Expected the five folded arithmetic masters only")
        for suffix in ("json","lef","spice"):
            file = f"{key}.{suffix}"
            if digest(folder/file)!=digest(archive/file):
                raise ValueError(f"Generated {file} differs from the verified library")
        expected.update(masters((folder/f"{key}.lef").read_text())[0])
        for name,row in evidence["cells"].items():
            if digest(folder/f"{name}.tcl")!=row["tcl_sha256"]:
                raise ValueError(f"Unexpected generated script for {name}")
            if not (folder/f"{name}.gds").is_file():
                raise ValueError(f"Missing generated GDS for {name}")
    sizes = masters((ROUTE/"cells.lef").read_text())[0]
    if any(n.startswith(HD) for n in sizes):
        if not os.environ.get("ASSEMBLY_REGISTERED"):
            raise ValueError("Use --registered with mixed-height HD banks")
        from hd import verify
        verify()
    for name,size in sizes.items():
        if not name.startswith(("pad",HD)) and expected.get(name)!=size:
            raise ValueError(f"Footprint mismatch for {name} in cells.lef")


def proxy_report(parts, owners, sizes):
    from geometry import ROUTE
    values = {}
    for line in (ROUTE/"source.spice").read_text().lower().splitlines():
        if line.startswith("cpad"):
            key,net,ground,value = line.split()
            if ground!="0" or not value.endswith("f") or net!=owners[key,"a"].lower():
                raise ValueError(f"Unexpected pad connection {line}")
            values[key] = Decimal(value[:-1])
    placed = {name:kind for name,(kind,*_) in parts.items() if kind.startswith("pad")}
    if placed.keys()!=values.keys():
        raise ValueError("Capacitor names differ between DEF and source")
    area = sum(sizes[k][0]*sizes[k][1] for k in placed.values())
    return {"count":len(values),"area_um2":area/1e6,"schematic_ff":float(sum(values.values()))}


def hole_diagnostic(checks,rules):
    """Allow a failing compiler report only for an independently confirmed M2 hole."""
    return (set(rules)=={"m2.7"} and checks.get("magic_rules")==["met2.7"]
            and checks.get("euclidean_rules")==["met2.7"])


def summarize(work):
    from check import graph
    from corners import corners
    from geometry import read, masters, ownership, ROUTE, TECH, TOP, DESIGN, FOLDED, FAMILY, ARCHIVE, DEF_FILE
    from drawing import image

    parts,ports,nets,counts = read()
    sizes,_ = masters((ROUTE/"cells.lef").read_text())
    caps = proxy_report(parts,ownership(parts,nets),sizes)
    if DESIGN in ("padfree","compiled") and caps["count"]:
        raise ValueError("This route still contains capacitor placeholders")
    kinds = Counter(p[0] for p in parts.values())
    from geometry import HD
    mixed = any(k.startswith(HD) for k in kinds)
    if mixed!=bool(os.environ.get("ASSEMBLY_REGISTERED")):
        raise ValueError("Mixed registered option must agree with routed masters")
    cell_area = sum(sizes[k][0]*sizes[k][1]*v for k,v in kinds.items())
    results = {}
    filling = bool(os.environ.get("ASSEMBLY_FILL_FROM"))
    checks = ["magic"] if filling else ["raw","magic"]
    if (work/"euclidean.log").exists():
        checks.append("euclidean")
    for key in checks:
        log = (work/f"{key}.log").read_text()
        hits = re.findall(r"^Total DRC errors found: (\d+)$",log,re.M)
        errors = [line for line in log.splitlines() if "Error while reading" in line]
        # Layer 81/4 marks every HD instance as a standard cell. Magic also
        # takes each noncontiguous HD band as a second top-level boundary.
        if mixed and errors and all(re.fullmatch(
                rf'Error while reading cell "{TOP}" \(byte position \d+\): Warning:  Cell {TOP} boundary was redefined\.',
                line) for line in errors):
            results[f"{key}_boundary_warnings"] = len(errors)
            errors = []
        if len(hits)!=1 or 'DRC style is now "drc(full)"' not in log or errors:
            raise ValueError(f"Check {key}.log for stream-in and DRC diagnostics")
        results[key] = int(hits[0])
        if key=="magic" and "exttospice finished." not in log:
            raise ValueError("Assembly extraction failed")
        if key=="raw" or results[key]:
            results[key+"_rules"] = sorted(set(re.findall(r"\(([^() ]+)\)\} \{\{",log)))
    db = ET.parse(work/f"{TOP}.lyrdb")
    categories = len(db.findall("categories/category"))
    items = db.findall("items/item")
    rules = Counter(item.findtext("category").strip("'") for item in items)
    holes = DESIGN=="compiled" and not mixed and not filling and hole_diagnostic(results,rules)
    if not categories or db.find("items") is None or (items and not (mixed or holes)):
        raise ValueError(f"Check {TOP}.lyrdb for KLayout markers")
    if results.get("euclidean") and not holes:
        raise ValueError(f"{results['euclidean']} Euclidean DRC errors")
    results.update(klayout_categories=categories,klayout_items=len(items))
    if mixed or holes:
        results["klayout_rules"] = rules
    if mixed:
        from banks import compare_boxes
        with TemporaryDirectory(dir=work,prefix="isolated_") as temporary:
            results["hd_boxes"] = compare_boxes(Path(temporary),parts.values(),
                                                 (work/"magic.log").read_text())
    results["met3_square_corners"] = corners(nets)
    if not (mixed or holes) and results["magic"] and (results["magic_rules"]!=["met3.2"] or results.get("euclidean")!=0
                              or not results["met3_square_corners"]):
        raise ValueError("Unexplained square-corner DRC errors")
    continuity = json.loads((work/"continuity.json").read_text())
    signals = continuity.pop("signals")
    if (signals.keys()!=nets.keys() or any(continuity[k] for k in ("missing","shorts","opens"))
            or continuity["distinct_conductors"]!=len(nets)):
        raise ValueError("Named-net continuity failed")
    spacing = json.loads((work/"spacing.json").read_text())
    if not mixed and any(row["below_gap"] or row.get("below_width") for row in spacing.values()):
        raise ValueError("Wire spacing or width failure")
    for rail in ("VSS","VDD"):
        if signals[rail]["pin_count"]!=len(parts) or signals[rail]["islands"]!=1:
            raise ValueError(f"Disconnected supply {rail}")
    circuit = graph((work/f"{TOP}.spice").read_text())
    (work/f"{TOP}.svg").write_text(image())
    evidence = {"design":TOP,"masters":kinds,"placements":len(parts),"ports":len(ports),
                "footprint_um2":cell_area/1e6,"capacitor_proxies":caps,
                "route":counts,"drc":results,"mos_graph":circuit,"spacing":spacing,
                "continuity":continuity,"power":{name:signals[name] for name in ("VSS","VDD")},
                "assembly":json.loads((work/"abuts.json").read_text()),
                "klayout":subprocess.check_output(["klayout","-v"],text=True).strip(),
                "magic":subprocess.check_output([MAGIC,"--version"],text=True).strip()}
    files = [ROUTE/k for k in ("cells.lef",DEF_FILE,"source.spice")]
    if holes:
        evidence["hole_diagnostic"] = True
    if filling:
        evidence["hole_fill"] = json.loads((work/"repairs.json").read_text())
        files.extend((work/"repairs.json",work/"verify.log"))
    if os.environ.get("ASSEMBLY_JOG_FROM"):
        original = Path(os.environ["ASSEMBLY_JOG_FROM"])
        evidence["corner_repair"] = json.loads((work/"repairs.json").read_text())
        evidence["corner_repair"]["source_report_sha256"] = digest(original/(original.name+".json"))
        files.append(work/"repairs.json")
    if os.environ.get("ASSEMBLY_CONTACTS_FROM"):
        evidence["contact_repair"] = json.loads((work/"repairs.json").read_text())
        files.append(work/"repairs.json")
    files += [HERE.parent/"autocell"/f"{k}.json" for k in ("tight","narrow")]
    files += [TECH,DECK,TECHFILE,work/"tiled.lydrc",work/"continuity.json",work/f"{TOP}.svg",
              work/f"{TOP}.gds",work/f"{TOP}.spice"]
    if FOLDED:
        files.extend(FOLDED/f"{FAMILY}.{ext}" for ext in ("json","spice","lef"))
        evidence["well_pairs"] = json.loads((work/"pairs.json").read_text())
    if mixed:
        files.append(HERE/"hd.sha256")
        evidence["registered_diagnostic"] = True
    if DESIGN=="compiled":
        from compiled import verify
        info = verify(ROUTE,registered=mixed)
        if round(1e6*info["cell_area_um2"])!=cell_area:
            raise ValueError("Physical footprint differs from compiler area")
        evidence["compiled"] = info
        files.extend(ROUTE/k for k in ("graph.json","inputs.json","results.json"))
    evidence["sha256"] = {((ARCHIVE.name+"/") if p.parent==FOLDED else "")+p.name:digest(p)
                          for p in files}
    return evidence


def generate(work):
    from geometry import TOP, FOLDED
    verify_inputs()
    if FOLDED:
        command(["klayout","-b","-r",HERE/"pairs.py"],work,"pairs.log")
    filling = bool(os.environ.get("ASSEMBLY_FILL_FROM"))
    if filling:
        command(["klayout","-b","-r",HERE/"holes.py","-rd","phase=prepare"],work,"prepare.log")
    if os.environ.get("ASSEMBLY_JOG_FROM"):
        from geometry import ROUTE
        from square import from_report
        from_report(Path(os.environ["ASSEMBLY_JOG_FROM"]),ROUTE,work)
    if os.environ.get("ASSEMBLY_CONTACTS_FROM"):
        from geometry import ROUTE
        from contacts import write
        write(Path(os.environ["ASSEMBLY_CONTACTS_FROM"]),ROUTE,work)
    command(["klayout","-b","-r",HERE/"assemble.py"],work,"assemble.py.log")
    if filling:
        command(["klayout","-b","-r",HERE/"holes.py","-rd","phase=verify"],work,"verify.log")
    command(["klayout","-b","-r",HERE/"continuity.py"],work,"continuity.py.log")
    if not filling:
        magic(work,TOP,raw=True)
    magic(work,TOP)
    if not os.environ.get("ASSEMBLY_REGISTERED") and "Total DRC errors found: 0\n" not in (work/"magic.log").read_text():
        magic(work,TOP,euclidean=True)
    (work/"tiled.lydrc").write_text(tiled())
    command(["klayout","-b","-r","tiled.lydrc","-rd",f"input={TOP}.gds",
             "-rd","topcell="+TOP,"-rd",f"output={TOP}.lyrdb"],work,"klayout.log")
    return summarize(work)


def main():
    for name in ("ASSEMBLY_PLACED","ASSEMBLY_FILL_FROM","ASSEMBLY_JOG_FROM","ASSEMBLY_REVISED_DEF",
                 "ASSEMBLY_FILL_JOGS","ASSEMBLY_CONTACTS_FROM"):
        os.environ.pop(name,None)
    parser = ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--tile",action="store_true",help="assemble the four-dot cut2_guide route")
    target.add_argument("--padfree",action="store_true",help="require a dot with no capacitor placeholders")
    target.add_argument("--compiled",type=Path,metavar="DIR",help="assemble a completed compile_route layout")
    parser.add_argument("--route",type=Path,help="route directory containing routed.def and cells.lef")
    parser.add_argument("--library",type=Path,help="directory containing tight and narrow GDS builds")
    library = parser.add_mutually_exclusive_group()
    library.add_argument("--folded",type=Path,help="folded arithmetic GDS directory with folded.json")
    library.add_argument("--weak",type=Path,help="weak arithmetic GDS directory with weak.json")
    library.add_argument("--trimmed",type=Path,help="trimmed arithmetic GDS directory with trimmed.json")
    parser.add_argument("--name",help="name of a separate GDS top and output directory")
    parser.add_argument("--registered",action="store_true",help="report mixed-row HD rule failures and exit nonzero")
    parser.add_argument("--regenerate",action="store_true",help="redraw compiled masters in a temporary directory")
    repair = parser.add_mutually_exclusive_group()
    repair.add_argument("--contacts-from",type=Path,metavar="DIR",help="adjust HD contacts on a separate registered layout")
    repair.add_argument("--jog-from",type=Path,metavar="DIR",help="shift equal-length wire jogs after a met3.2 diagnostic")
    repair.add_argument("--fill-from",type=Path,metavar="DIR",help="fill enclosed small metal 2 holes in a separate assembly")
    parser.add_argument("--shift-jogs",action="store_true",help="also clear square metal 3 corners with --fill-from")
    parser.add_argument("--out",type=Path,default=BUILD/"assembly")
    args = parser.parse_args()
    if args.contacts_from and not args.registered:
        parser.error("--contacts-from requires --registered")
    if args.shift_jogs:
        if not args.fill_from:
            parser.error("--shift-jogs requires --fill-from")
        os.environ["ASSEMBLY_FILL_JOGS"] = "1"
    design = "tile" if args.tile else "padfree" if args.padfree else "dot4"
    if args.regenerate and (not args.compiled or args.folded or args.weak or args.library):
        parser.error("--regenerate requires --compiled and no externally supplied library")
    if args.compiled:
        if args.route or args.trimmed:
            parser.error("--compiled selects the route and its supported library families")
        import compiled
        design = "compiled"
        args.route = args.compiled
        compiled.verify(args.route,registered=args.registered)
        graph = json.loads((args.route/"graph.json").read_text())
        args.name = args.name or graph["design"]
    if args.name and (not re.fullmatch(r"[a-z][a-z0-9_]*",args.name) or
                      args.name in ("dot4","tile","padfree","raw","magic","euclidean")):
        parser.error("Choose a distinct top name with lowercase letters, digits and underscores")
    overlay = args.folded or args.trimmed or args.weak
    family = "weak" if args.weak else "trimmed" if args.trimmed else "folded"
    if args.trimmed and (args.trimmed/"relay_and.json").is_file():
        family = "relay_and"
    if overlay and not args.compiled:
        if not args.route:
            parser.error("Pass the route using the selected library via --route")
        os.environ["ASSEMBLY_FOLDED"] = str(overlay.resolve())
        os.environ["ASSEMBLY_FAMILY"] = family
    if args.registered:
        if not args.route or not args.name:
            parser.error("--registered requires a separate --route and --name")
        os.environ["ASSEMBLY_REGISTERED"] = "1"
    os.environ["ASSEMBLY_DESIGN"] = design
    os.environ["ASSEMBLY_TOP"] = args.name or ((family+"_") if overlay else "")+design
    default = BUILD/"compact_route"/("cut2_guide" if args.tile else "dot4_padfree" if args.padfree else "dot4_tight")
    os.environ["ASSEMBLY_ROUTE"] = str((args.route or default).resolve())
    if args.library:
        os.environ["ASSEMBLY_LIBRARY"] = str(args.library.resolve())
    TOP = os.environ["ASSEMBLY_TOP"]
    dest = args.out/TOP
    if dest.resolve()==Path(os.environ["ASSEMBLY_ROUTE"]):
        parser.error("Use an assembly output directory distinct from the route inputs")
    prior = args.fill_from or args.jog_from or args.contacts_from
    if prior and (not args.compiled or prior.resolve()==dest.resolve()):
        parser.error("A mask edit requires --compiled and a distinct destination")
    dest.mkdir(parents=True,exist_ok=True)
    summary = dest/f"{TOP}.json"
    summary.unlink(missing_ok=True)
    scratch = Path("/dev/shm")
    tmp = scratch if scratch.is_dir() and shutil.disk_usage(scratch).free>500_000_000 else None
    with TemporaryDirectory(dir=tmp,prefix="wavepipe_assembly_") as td:
        work = Path(td)
        try:
            if prior:
                kind = ("ASSEMBLY_FILL_FROM" if args.fill_from else
                        "ASSEMBLY_JOG_FROM" if args.jog_from else "ASSEMBLY_CONTACTS_FROM")
                os.environ[kind] = str(prior.resolve())
                os.environ["ASSEMBLY_REVISED_DEF"] = str(work/"routed.def")
            if args.compiled:
                compiled.setup(args,work,graph)
            results = generate(work)
            if args.compiled and not args.registered and not results.get("hole_diagnostic"):
                from export import export
                (work/summary.name).write_text(json.dumps(results))
                export(work)
                for name in ("export.json","flat.inc",f"{TOP}.ports.spice"):
                    results["sha256"][name] = digest(work/name)
        finally:
            for p in work.iterdir():
                if p.is_file() and p.name not in ("raw.gds",summary.name) and p.suffix!=".ext":
                    shutil.copyfile(p,dest/p.name)
    summary.write_text(json.dumps(results,indent=2,sort_keys=True)+"\n")
    if results.get("hole_diagnostic"):
        raise SystemExit(f"Metal 2 holes need review in {summary}. Use --fill-from {dest} with a new output name")
    if args.registered and (results["drc"]["magic"] or results["drc"]["klayout_items"] or
                            any(r["below_gap"] or r.get("below_width") for r in results["spacing"].values())):
        raise SystemExit(f"Mixed-row diagnostic has unresolved design rules in {summary}")
    if results["drc"]["magic"]:
        raise SystemExit(f"Review square-corner Magic markers in {summary}")
    print(f"Verified {summary}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError,FileNotFoundError,KeyError) as error:
        raise SystemExit(f"Assembly failed. {error}") from None
