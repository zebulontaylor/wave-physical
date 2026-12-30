"""Compile SKY130A transistor subcircuits and verify the resulting physical views."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

from draw import DEST, HEIGHT, LAYOUT, SURF, transistors
from drawing import drawing
from place import place, phases, PITCHES
from route import route
from views import access, checked_deck, directions, macro
from build import invoke, reproduce, digest, MAGIC, TECH

sys.path.insert(0, str(SURF.parent))
EXAMPLES = ("auto", "control", "weak", "variant", "tight", "narrow")


def example(profile):
    if profile not in EXAMPLES:
        raise ValueError(f"Unknown library {profile}")
    if profile in ("control", "weak", "narrow"):
        paths = ["and.spice", "pulses/chain.spice", "io/io.spice", "io/fanout.spice"]
        parts = [(SURF/k).read_text() for k in paths]
        options = {}
        drivers = [("inv", "in out vdd", [70, 80, 115, 230, 240]), ("surf_tap", "a b y vdd", [240])]
        if profile == "weak":
            drivers = [("inv", "in out vdd", [50, 55, 95])]
        elif profile == "narrow":
            drivers[0] = ("inv", "in out vdd", [50, 55, 70, 80, 95, 115, 230, 240])
        for subckt, ports, sizes in drivers:
            for size in sizes:
                name = f"{subckt}_{size:03}"
                parts.append(f".subckt {name} {ports}\nXdrive {ports} {subckt} wn={size/100:.2f}\n.ends\n")
                options[name] = {}
        if profile != "weak":
            options.update(surf_tx2={}, surf_rx={}, surf_tx={}, surf_tx4={})
        return "\n".join(parts), options

    from surfing.lean.family import cells, PROFILES
    options = dict.fromkeys(("sbuf", "sand", "sxor", "smaj", "sxor3"), {})
    if profile == "variant":
        options = {"sbuf": {}, "sand": {}}
    model = cells(**PROFILES["primary" if profile == "variant" else "inset"])
    return "\n".join([(SURF/"and.spice").read_text(), *model.values()]), options


def synthesize(paths, name, params=None, *, pitch=690, tries=8, complementary=False):
    """Try the ranked row pairs in order until the signal graph routes."""
    if tries < 1:
        raise ValueError("Choose at least one placement attempt")
    for variant in range(tries):
        rowpair = place(paths, name, params, pitch=pitch, variant=variant, complementary=complementary)
        if "vdd" not in rowpair.ports:
            raise ValueError(f"Include vdd in the port list for {name}")
        for placement in phases(rowpair, pitch):
            try:
                cell, terminals, ports = transistors(placement, reach=460 if pitch == 920 else 230)
            except ValueError as error:
                last = str(error)
                continue
            try:
                stats = route(cell, terminals, ports)
            except ValueError as error:
                last = str(error)
                break
            return placement, cell, variant, stats
    raise ValueError(f"{name} failed after {tries} placement attempts. Last error was {last}")


def compile_cell(paths, name, params=None, *, pitch=690, paired=False):
    """Prefer aligned complementary fingers when both networks permit them."""
    if paired:
        try:
            return (*synthesize(paths, name, params, pitch=pitch, complementary=True), True)
        except ValueError:
            # Different gate sets or width ratios require independent rows.
            pass
    return (*synthesize(paths, name, params, pitch=pitch), False)


def abut(macros, folder):
    bounds = {c.name: [c.width, HEIGHT] for c in macros}
    (folder/"bounds.json").write_text(json.dumps(bounds))
    deck = TECH.parent/"sky130.lydrc"
    report = folder/"abut.lyrdb"
    report.unlink(missing_ok=True)
    with (folder/"klayout.log").open("w") as log:
        for args in ([LAYOUT/"abut.py"], [deck, "-rd", "input=abut.gds", "-rd",
                      "topcell=abut", "-rd", "output=abut.lyrdb"]):
            subprocess.run(["klayout", "-b", "-r", *args], cwd=folder, check=True,
                           stdout=log, stderr=subprocess.STDOUT)
    root = ET.parse(report)
    if not root.findall("categories/category") or root.find("items") is None or root.findall("items/item"):
        raise ValueError(f"Check {report} for mirrored array DRC")
    return {"klayout": subprocess.check_output(["klayout", "-v"], text=True).strip(),
            "deck_sha256": digest(deck), "items": 0, "instances": 4*len(macros),
            "implant_bridge_nm2": json.loads((folder/"implant_nm2.json").read_text())}


def generate(profile, source, tops, *, pitch=690, outputs=None, paired=False, out=DEST):
    if not re.fullmatch(r"[a-z][a-z0-9_]*", profile) or not tops:
        raise ValueError("Expected a library name and at least one subcircuit")
    for top in tops:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", top) or top in ("source", "abut", profile):
            raise ValueError(f"Unsupported or reserved top name {top!r}")
    folder = Path(out).resolve()/profile
    checks = folder/"access"
    checks.mkdir(parents=True, exist_ok=True)
    summary = folder/f"{profile}.json"
    summary.unlink(missing_ok=True)
    spice, lef = folder/f"{profile}.spice", folder/f"{profile}.lef"
    spice.unlink(missing_ok=True)
    lef.unlink(missing_ok=True)
    schematic = folder/"source.spice"
    schematic.write_text(source)
    macros, decks, abstracts, rows = [], [], [], {}
    for name, params in tops.items():
        placement, c, index, stats, aligned = compile_cell([schematic], name, params,
                                                          pitch=pitch, paired=paired)
        pins = directions(placement, outputs)
        abstracts.append(macro(c, pins))
        macros.append(c)
        (folder/f"{name}.svg").write_text(drawing(c, placement, stats))
        (folder/f"{name}.rows.json").write_text(json.dumps(asdict(placement), indent=2)+"\n")
        if not all(path.is_file() for path in (MAGIC, TECH, TECH.parent/"sky130.lydrc")):
            raise ValueError("Missing Magic or SKY130A rules. Run bash surfing/layout/setup.sh")
        if not shutil.which("klayout"):
            raise ValueError("Install KLayout and put its klayout executable on PATH")
        reproduce(c, folder)
        netlist, caps = checked_deck(placement, (folder/"readback"/f"{name}.spice").read_text())
        decks.append(netlist)
        invoke(name, access(c).script(), checks)
        fingers = [p for row in placement.rows.values() for p in row]
        row = {"width_um": c.width/1000, "height_um": HEIGHT/1000,
               "area_um2": c.width*HEIGHT/1e6, "drawn_fets": len(fingers),
               "logical_fets": len(placement.devices), "params": params, "directions": pins,
               "pin_centres_nm": c.pins, "incident_wire_ff": caps,
               "shared_diffusions": sum(p.share_left for p in fingers),
               "placement_rank": index, "route": stats, "ports": placement.ports,
               "tcl_sha256": digest(folder/f"{name}.tcl"), "drc_errors": 0,
               "gds_roundtrip_match": True, "mos_graph_match": True, "access_drc_errors": 0}
        rows[name] = row
        if paired:
            row["complementary"] = aligned
        print(profile, name, row["area_um2"], len(fingers), flush=True)
    array = abut(macros, folder)
    spice.write_text("".join(decks))
    lef.write_text("VERSION 5.8 ;\n"+"".join(abstracts)+"END LIBRARY\n")
    helpers = ("abstract.py", "abut.py", "build.py", "cells.py", "compare.py", "setup.sh")
    report = {"cells": rows, "profile": profile, "pitch_nm": pitch,
              "schematic_sha256": digest(schematic), "abutment": array,
              "magic": subprocess.check_output([MAGIC, "--version"], text=True).strip(),
              "tech_sha256": {p.name: digest(p) for p in sorted(TECH.parent.glob("sky130A*.tech"))},
              "layout_sha256": {name: digest(LAYOUT/name) for name in helpers},
              "sha256": {p.name: digest(p) for p in (spice, lef)}}
    summary.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    print(f"Verified {summary}")


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    select = parser.add_mutually_exclusive_group(required=True)
    select.add_argument("--example", choices=EXAMPLES, help="regenerate a measured library")
    select.add_argument("--top", type=str.lower, help="subcircuit to synthesize")
    parser.add_argument("files", nargs="*", type=Path, help="SPICE source files in include order")
    parser.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--output", type=str.lower, action="append", help="explicit output pin, repeat as needed")
    parser.add_argument("--pitch", type=int, choices=PITCHES, help="minimum gate pitch in nm (default 690)")
    parser.add_argument("--paired", action="store_true", help="try aligned complementary fingers first")
    parser.add_argument("--out", type=Path, default=DEST, metavar="DIR",
                        help="write to DIR/<library>/ or DIR/custom_<top>/")
    args = parser.parse_args(argv)
    try:
        if args.example:
            if args.files or args.param or args.output or args.pitch or args.paired:
                parser.error("Use --top to supply custom sources, dimensions or pins")
            pitch = 480 if args.example in ("tight", "narrow") else 690
            generate(args.example, *example(args.example), pitch=pitch,
                     paired=args.example == "narrow", out=args.out)
        else:
            if not args.files:
                parser.error("Supply the SPICE files that define the top and all its devices")
            params = {}
            for entry in args.param:
                key, _, value = entry.lower().partition("=")
                if not key or not value or key in params:
                    parser.error(f"Invalid or duplicate parameter {entry!r}")
                params[key] = value
            source = "\n".join(p.read_text() for p in args.files)
            generate("custom_"+args.top, source, {args.top: params}, pitch=args.pitch or 690,
                     outputs=args.output, paired=args.paired, out=args.out)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
