"""Build compact timing-reset cell layouts and compare the extracted circuits."""

from argparse import ArgumentParser
from copy import deepcopy
import json
import subprocess
import sys
import xml.etree.ElementTree as ET

from compact import compact, DEST, HERE, LAYOUT, HEIGHT
from joined import joined
from abstract import lef
from build import invoke, reproduce, digest, MAGIC, TECH
from compare import SCHEMATICS, extracted

sys.path.insert(0, str(HERE.parents[1]))
from surfing.lean.family import cells, PROFILES
from surfing.wires.clearance import cell_edges

NAMES = ("sbuf", "sand", "sxor", "smaj", "sxor3")
CASES = ("primary", "single", "short", "strong", "joined", "inset")


def drawings(profile):
    if profile in ("joined", "inset"):
        return [joined(n, inset=profile == "inset") for n in NAMES]
    options = PROFILES[profile]
    regular = int(1000*options.get("keep", 1.2))
    xor = int(1000*options.get("parity", .8))
    buf = int(1000*(options.get("buf", 1) or 0))
    early = 1000 if options.get("short") else None
    return [compact(n, xor if n == "sxor3" else regular, buf, early) for n in NAMES]


def source(profile):
    model = cells(**PROFILES[profile])
    return "\n".join([(HERE.parent/"and.spice").read_text(), model["dual.spice"], model["keeper.spice"]])


def access(original):
    """Check simultaneous via access without adding the fixture's capacitance."""
    c = deepcopy(original)
    for y in (0, HEIGHT):
        c.rect("m1", 0, y-240, c.width, y+240)
        c.rect("m2", 0, y-185, c.width, y+185)
    for x, y in c.pins.values():
        c.pad("v2", x, y, 140, 140)
        c.pad("m3", x, y, 370, 165)
    return c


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


def generate(profile):
    folder = DEST/profile
    checks = folder/"access"
    checks.mkdir(parents=True, exist_ok=True)
    macros = drawings(profile)
    abstract = lef(macros)
    if profile == "strong" and abstract != lef(drawings("short")):
        raise ValueError("The keeper size changed an external pin or obstruction")
    if any(edges for _, _, edges in cell_edges(abstract).values()):
        raise ValueError("Met2 power grid conflict")
    (folder/f"{profile}.lef").write_text(abstract)
    schematic = folder/"source.spice"
    schematic.write_text(source(profile))
    decks, rows = [], {}
    old = SCHEMATICS.copy()
    try:
        SCHEMATICS[:] = [schematic]
        for c in macros:
            name = c.name
            reproduce(c, folder)
            raw = (folder/"readback"/f"{name}.spice").read_text()
            netlist, count, caps = extracted(name, raw)
            decks.append(netlist)
            row = {"width_um": c.width/1000, "height_um": HEIGHT/1000,
                   "area_um2": c.width*HEIGHT/1e6, "drawn_fets": count, "pin_centres_nm": c.pins,
                   "incident_wire_ff": caps, "drc_errors": 0, "gds_roundtrip_match": True,
                   "mos_graph_match": True}
            rows[name] = row
            print(profile, name, row["area_um2"], count, flush=True)
    finally:
        SCHEMATICS[:] = old
    (folder/f"{profile}.spice").write_text("".join(decks))
    for c in macros:
        invoke(c.name, access(c).script(), checks)
        rows[c.name]["access_drc_errors"] = 0
    inputs = [HERE/"compact.py", HERE/"generate.py", HERE/"joined.py",
              folder/f"{profile}.spice", folder/f"{profile}.lef"]
    helpers = ("abstract.py", "abut.py", "build.py", "cells.py", "compare.py", "raised.py", "setup.sh")
    report = {"cells": rows, "profile": profile, "schematic_sha256": digest(schematic),
              "abutment": abut(macros, folder),
              "magic": subprocess.check_output([MAGIC, "--version"], text=True).strip(),
              "tech_sha256": {p.name: digest(p) for p in sorted(TECH.parent.glob("sky130A*.tech"))},
              "layout_sha256": {name: digest(LAYOUT/name) for name in helpers},
              "sha256": {p.name: digest(p) for p in inputs}}
    (folder/f"{profile}.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("profiles", nargs="*")
    for key in parser.parse_args().profiles or CASES:
        if key not in CASES:
            parser.error(f"choose from {CASES}")
        generate(key)
