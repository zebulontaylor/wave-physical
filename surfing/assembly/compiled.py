"""Bind a routed compiler graph to its generated cell views and SPICE source."""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SURF = ROOT/"surfing"
BUILD = ROOT/"build/surfing"
LIBRARIES = {"tight":"autocell","folded":"cell_shrink","weak":"boost_power","stagger":"exit_access"}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def profile(graph,registered=False):
    expected = "compiled_registered" if registered else "compiled"
    if graph.get("topology")=="compiled_registered" and not registered:
        raise ValueError("Use --registered to check a compiled block with HD interface rows")
    if (graph.get("topology")!=expected or graph.get("profile") not in LIBRARIES
            or graph.get("control_profile")!="narrow" or graph.get("padfree") is not True):
        raise ValueError(f"Expected a pad-free {expected} graph with narrow controls and tight, folded, stagger or weak logic")
    if not graph.get("physical_kinds") or Counter(graph["physical_kinds"].values())!=graph.get("counts"):
        raise ValueError("Missing or inconsistent physical master counts")
    if not isinstance(graph.get("design"),str) or not graph["design"]:
        raise ValueError("Missing compiled design name")
    return graph["profile"]


def check_source(folder, graph,registered=False):
    """Recreate signal ownership and width choices from the source deck."""
    sys.path.insert(0,str(ROOT))
    from surfing.wires import build
    from surfing.compact_route import route as cells

    family = profile(graph,registered)
    logic = SURF/LIBRARIES[family]/(family+".lef")
    controls = SURF/"autocell/narrow.lef"
    for key,source in (("deck",folder/"source.spice"), ("layout",logic), ("support",controls),
                       ("dense_spice",logic.with_suffix(".spice")),
                       ("narrow_spice",controls.with_suffix(".spice"))):
        if digest(source)!=graph[key+"_sha256"]:
            raise ValueError(f"Compiled design uses a different {source.name}")
    deck = (folder/"source.spice").read_text()
    if registered:
        from surfing.compile_io.interface import HD,device
        tech = Path(os.environ.get("SKY130HD",ROOT.parents[1]/"AccumulatorEvaluation/OpenROAD/test/sky130hd"))
        standard = tech/"sky130hd_std_cell.lef"
        if digest(standard)!=graph["hd_lef_sha256"]:
            raise ValueError("HD library differs from the registered placement")
        expected = [device(name,kind,pins,graph["physical_kinds"][name])
                    for name,(kind,pins) in graph["cells"].items()]
        if sorted(expected)!=sorted(deck.splitlines()):
            raise ValueError("Registered SPICE pin bindings or masters differ")
    else:
        rebuilt = build.connectivity(deck)
        for key in ("cells","nets","branches","ports"):
            if rebuilt[key]!=graph[key]:
                raise ValueError(f"SPICE and compiled {key} differ")
        if cells.generated_controls(deck,rebuilt,graph["ladder"])!=graph["physical_kinds"]:
            raise ValueError("Compiled transistor drive choices differ from physical masters")
    lef = (folder/"cells.lef").read_text()
    for kind in graph["counts"]:
        if registered and kind.startswith(HD):
            original = build.macro_text(standard.read_text(),kind)
            original = re.sub(r"SIZE\s+(\S+)\s+BY\s+(\S+)",r"SIZE \1 BY \2",original)
        else:
            library = logic if kind in cells.DATA else controls
            original = build.macro_text(library.read_text(),kind)
        if original!=build.macro_text(lef,kind):
            raise ValueError(f"Unexpected LEF geometry for {kind}")


def verify(folder,registered=False):
    for name in ("graph.json","source.spice","cells.lef","inputs.json","routed.def","results.json"):
        if not (folder/name).is_file():
            raise ValueError(f"Expected a completed compiler route, missing {folder/name}")
    graph = json.loads((folder/"graph.json").read_text())
    check_source(folder,graph,registered)
    report = json.loads((folder/"results.json").read_text())
    if (not report["routed"] or report["router_violations"]!=0 or report["counts"]!=graph["counts"]
            or report["physical_cells"]!=len(graph["cells"])):
        raise ValueError("Expected a completed route with no router violations")
    # Check the actual DEF as well as the graph and the LEFs. A second
    # routing of the same logic can have a different metal pattern.
    manifest = json.loads((folder/"inputs.json").read_text())
    for name in ("routed.def","graph.json","source.spice","cells.lef","inputs.json"):
        h = digest(folder/name)
        if h!=report["sha256"][name] or (name not in ("routed.def","inputs.json") and h!=manifest[name]):
            raise ValueError(f"Route checksum mismatch for {name}")
    return {k:graph[k] for k in ("design","profile","control_profile","depth","ladder",
                                  "lower_sha256","vectors_sha256","cell_area_um2")}


def setup(args,work,graph):
    """Resolve only measured libraries. Generate any missing default views privately."""
    family = graph["profile"]
    if (args.folded and family!="folded") or (args.weak and family!="weak"):
        raise ValueError(f"The compiled graph requires {family} arithmetic masters")
    if os.environ["ASSEMBLY_TOP"] in graph["counts"]:
        raise ValueError("Choose a GDS top distinct from all routed cell names")
    roots = (BUILD/"autocell",BUILD/"compact_route/dot4_tight_cells")
    complete = (folder for folder in roots if all(
        (folder/key/f"{key}.json").is_file() for key in ("tight","narrow")))
    library = args.library or next(complete,None)
    supplied = args.folded or args.weak
    overlay = supplied or BUILD/LIBRARIES[family]/family
    out = work/"masters"

    def generate(script,*options):
        cmd = [sys.executable,"-B",SURF/script,*options,"--out",out]
        subprocess.run(cmd,check=True)

    if args.regenerate or library is None:
        for name in ("tight","narrow"):
            generate("autocell/generate.py","--example",name)
        library = out
    os.environ["ASSEMBLY_LIBRARY"] = str(library.resolve())
    os.environ.pop("ASSEMBLY_FOLDED",None)
    if family in ("folded","weak","stagger"):
        if args.regenerate or (not supplied and not overlay.exists()):
            overlay = out/family
            if family in ("weak","stagger"):
                script = "boost_power/layout.py" if family=="weak" else "exit_access/stagger.py"
                subprocess.run([sys.executable,"-BS",SURF/script,overlay],check=True)
            else:
                generate("cell_shrink/fold.py")
        os.environ["ASSEMBLY_FOLDED"] = str(overlay.resolve())
    os.environ["ASSEMBLY_FAMILY"] = family
