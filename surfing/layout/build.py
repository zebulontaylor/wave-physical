"""Produce the SKY130A GDS, LEF and verified SPICE cell views."""

import hashlib
import json
import os
import subprocess
import xml.etree.ElementTree as ET
from decimal import Decimal

from abstract import lef
from tracks import routed
from alternate import parity
from cells import BUILD, GATES, HEIGHT, checks, surfing
from compare import HERE, SCHEMATICS, extracted
from support import BOOST, INVERTERS, SUPPORT, static, strapped

MAGIC = BUILD / "tools/bin/magic"
TECH = BUILD / "pdk/sky130A.tech"
TRACKS = ("sxor", "smaj")
TRACK_VIEWS = ("tracks.spice", "tracks.lef")

LIBRARIES = {
    "rails.spice": ("sbuf", "sand", "sxor", "smaj"),
    "support.spice": (*INVERTERS, "surf_tap", "surf_tx", "surf_rx"),
    "fanout.spice": ("surf_tx2", "surf_tx4"),
    "parity.spice": ("sxor3",),
    "majority.spice": ("smaj_footer",),
    "single.spice": ("surf",),
    "sense.spice": ("surf_rx_sense",),
    "sense2.spice": ("surf_rx_sense2",),
    "keeper.spice": ("sxor3_keep",),
    "boost.spice": (*BOOST, "inv_230_2x", "inv_230_3x"),
}
ABSTRACTS = {"cells.lef": tuple(GATES), "support.lef": SUPPORT,
             "boost.lef": BOOST, "sense.lef": ("surf_rx_sense",),
             "sense2.lef": ("surf_rx_sense2",), "keeper.lef": ("sxor3_keep",),
             "alternate.lef": ("surf_tx2", "surf_tx4", "sxor3")}
SOURCES = [*SCHEMATICS, HERE.parent/"fused/keeper.spice", HERE.parent/"cells/balanced/majority.spice",
           *(HERE/name for name in ("tracks.py", "cells.py", "support.py", "alternate.py",
                                     "abstract.py", "compare.py", "deck.py", "setup.sh",
                                     "build.py", "abut.py"))]


def cells():
    result = {}
    for names in LIBRARIES.values():
        for name in names:
            if name in GATES or name == "smaj_footer":
                result[name] = surfing(name)
            elif name in ("sxor3", "sxor3_keep"):
                result[name] = parity(name == "sxor3_keep")
            elif name.endswith(("_2x", "_3x")):
                result[name] = strapped(name)
            else:
                result[name] = static(name)
    return result


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def invoke(name, script, folder):
    for extension in (".mag", ".gds", ".ext", ".spice"):
        (folder/(name+extension)).unlink(missing_ok=True)
    (folder/f"{name}.tcl").write_text(script)
    log = folder/f"{name}.log"
    with log.open("w") as f:
        subprocess.run([MAGIC, "-dnull", "-noconsole", "-T", TECH, f"{name}.tcl"],
                       cwd=folder, check=True, stdout=f, stderr=subprocess.STDOUT,
                       env={**os.environ, "HOME": str(BUILD)})
    text = log.read_text()
    for entry in ("DRC style is now \"drc(full)\"", "Total DRC errors found: 0",
                  "No errors found.", "exttospice finished."):
        if text.count(entry+"\n") != 1:
            raise ValueError(f"Check {log}, missing {entry}")
    return (folder/f"{name}.spice").read_text()


def reproduce(cell, dest=BUILD):
    name = cell.name
    (dest/"readback").mkdir(parents=True, exist_ok=True)
    original = invoke(name, cell.script(), dest)
    script = f"scalegrid 1 2\ndrc off\ngds read ../{name}.gds\nload {name}\n"
    reloaded = invoke(name, script+checks(), dest/"readback")
    if original != reloaded:
        raise ValueError(f"{name} changed after GDS round trip")


def model(name):
    if name == "sxor3_keep":
        return "sxor3", {}, "sxor3"
    suffix = ""
    if name.endswith(("_2x", "_3x")):
        name, suffix = name[:-3], name[-3:]
    wn = INVERTERS.get(name, 2400 if name == "surf_tap" else None)
    source = "inv" if name in INVERTERS else name
    alias = f"{source}_{wn//10:03d}" if wn else name
    return source, {"wn": Decimal(wn)/1000} if wn else {}, alias+suffix


def layout_row(c, folder=BUILD):
    name = c.name
    source, args, alias = model(name)
    text, n, caps = extracted(name, (folder/"readback"/f"{name}.spice").read_text(), args, source, alias)
    if set(c.labels) != set(text.splitlines()[0].split()[2:]) | {"vss"}:
        raise ValueError(f"{name} has different ports in SPICE and LEF")
    return text, {
        "width_um": c.width/1000, "height_um": HEIGHT/1000, "area_um2": c.width*HEIGHT/1e6,
        "drawn_fets": n, "spice_name": alias, "pin_centres_nm": c.pins,
        "incident_wire_ff": caps, "drc_errors": 0, "mos_graph_match": True,
        "gds_roundtrip_match": True,
    }


def abut(library):
    bounds = {c.name: [c.width, HEIGHT] for c in library.values()}
    (BUILD/"bounds.json").write_text(json.dumps(bounds))
    cmd = ["klayout", "-b", "-r"]
    with (BUILD/"klayout.log").open("w") as f:
        subprocess.run([*cmd, HERE/"abut.py"], cwd=BUILD, check=True, stdout=f,
                       stderr=subprocess.STDOUT)
        report = BUILD/"abut.lyrdb"
        report.unlink(missing_ok=True)
        subprocess.run([*cmd, "pdk/sky130.lydrc", "-rd", "input=abut.gds", "-rd",
                        "topcell=abut", "-rd", "output=abut.lyrdb"], cwd=BUILD, check=True,
                       stdout=f, stderr=subprocess.STDOUT)
    root = ET.parse(report)
    if root.find("items") is None or root.findall("items/item") or not root.findall("categories/category"):
        raise ValueError(f"Check {report} for abutment DRC")
    return {"klayout": subprocess.check_output(["klayout", "-v"], text=True).strip(),
            "items": 0, "instances": 4*len(library),
            "implant_bridge_nm2": json.loads((BUILD/"implant_nm2.json").read_text())}


def report(library, abutment):
    manifest = {
        "magic": subprocess.check_output([MAGIC, "--version"], text=True).strip(),
        "sky130A_sha256": {p.name: digest(p) for p in sorted(TECH.parent.glob("sky130A*.tech"))},
        "sources_sha256": {str(p.relative_to(HERE.parent)): digest(p) for p in SOURCES},
        "abutment": abutment, "cells": {}, "views_sha256": {},
    }
    for filename, names in LIBRARIES.items():
        parts = []
        for name in names:
            spice, row = layout_row(library[name])
            parts.append(spice)
            manifest["cells"][name] = row
        (BUILD/filename).write_text("".join(parts))
    for filename, names in ABSTRACTS.items():
        (BUILD/filename).write_text(lef(library[name] for name in names))
    # The alternative access windows preserve the original pin names.
    parts = []
    manifest["track_variants"] = {}
    for name in LIBRARIES["rails.spice"]:
        if name in TRACKS:
            text, row = layout_row(routed(name), BUILD/"tracks")
            manifest["track_variants"][name] = row
        else:
            text, _ = layout_row(library[name])
        parts.append(text)
    (BUILD/"tracks.spice").write_text("".join(parts))
    (BUILD/"tracks.lef").write_text(lef(map(routed, GATES)))
    for filename in (*LIBRARIES, *ABSTRACTS, *TRACK_VIEWS):
        manifest["views_sha256"][filename] = digest(BUILD/filename)
    (BUILD/"results.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n")


def main():
    library = cells()
    for c in library.values():
        reproduce(c)
        print(f"{c.name}   {c.width/1000:.2f} x {HEIGHT/1000:.2f} um", flush=True)
    for name in TRACKS:
        reproduce(routed(name), BUILD/"tracks")
    report(library, abut(library))
    print(BUILD/"results.json")


if __name__ == "__main__":
    main()
