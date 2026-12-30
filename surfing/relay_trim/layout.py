"""Generate the smaller folded cells after removing their NMOS rail assists."""

import json
import re
import sys
from argparse import ArgumentParser
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.cell_shrink import fold

LIBRARY = "trimmed"
TRIMMED = ("sbuf", "sand", "smaj")
KINDS = (*TRIMMED, "sxor", "sxor3")
FAMILIES = {"trimmed": TRIMMED, "relay_and": ("sbuf", "sand")}
SCRATCH = Path("/dev/shm/wavepipe_relay_trim")


def source(profile=LIBRARY):
    src, _ = fold.generate.example("tight")
    device = "Xboost vdd fast y ndev w=0.8\n"
    if src.count(device) != 1:
        raise ValueError("Expected one shared srail assist")
    (block,) = re.findall(r"^\.subckt srail .*?^\.ends$", src, re.MULTILINE | re.DOTALL)
    no_boost = block.replace("srail ", "precharge ").replace(device, "")
    src = src.replace(block, block + "\n\n" + no_boost)
    for kind in FAMILIES[profile]:
        (gate,) = re.findall(rf"^\.subckt {kind} .*?^\.ends$", src, re.MULTILINE | re.DOTALL)
        src = src.replace(gate, gate.replace(" srail\n", " precharge\n"))
    return src


def synthesize(path, name):
    if name != "sbuf":
        return fold.synthesize(path, name)
    # The second drain contact would be blocked on track 4. Open the
    # first diffusion pair 50 nm to land it on track 5 in both rows.
    ports, devices = fold._flatten(fold._read([path]), name, {})
    width, _, rows = fold.candidates(devices, False)[0]
    if width != 3680:
        raise ValueError("Expected an eight-site dual-rail relay")
    shifted = {
        k: [replace(q, x=q.x + (50 if j else 0)) for j, q in enumerate(y)] for k, y in rows.items()
    }
    pair = fold.Placement(name, ports, devices, shifted)
    cell, points, signals = fold.draw(pair, width)
    return pair, cell, fold.route(cell, points, signals)


def build(dest, profile=LIBRARY):
    fixture = dest / "access"
    fixture.mkdir(parents=True, exist_ok=True)
    src = dest / "source.spice"
    src.write_text(source(profile))
    records = {}
    cells = []
    decks = []
    abstracts = []
    for name in KINDS:
        pair, cell, stats = synthesize(src, name)
        pins = fold.directions(pair)
        fold.reproduce(cell, dest)
        body, caps = fold.checked_deck(pair, (dest / "readback" / f"{name}.spice").read_text())
        fold.invoke(name, fold.access(cell).script(), fixture)
        cells.append(cell)
        decks.append(body)
        abstracts.append(fold.macro(cell, pins))
        records[name] = {
            "width_um": cell.width / 1000,
            "height_um": fold.HEIGHT / 1000,
            "area_um2": cell.width * fold.HEIGHT / 1e6,
            "drawn_fets": sum(map(len, pair.rows.values())),
            "logical_fets": len(pair.devices),
            "directions": pins,
            "ports": pair.ports,
            "pin_centres_nm": cell.pins,
            "route": stats,
            "incident_wire_ff": caps,
            "drc_errors": 0,
            "access_drc_errors": 0,
            "gds_roundtrip_match": True,
            "mos_graph_match": True,
            "tcl_sha256": fold.digest(dest / f"{name}.tcl"),
        }
        print(name, cell.width // 460, "sites", flush=True)
    abutment = fold.generate.abut(cells, dest)
    lef = dest / f"{profile}.lef"
    spice = dest / f"{profile}.spice"
    lef.write_text("VERSION 5.8 ;\n" + "".join(abstracts) + "END LIBRARY\n")
    spice.write_text("".join(decks))
    report = {
        "cells": records,
        "profile": profile,
        "schematic_sha256": fold.digest(src),
        "abutment": abutment,
        "tech_sha256": fold.digest(fold.TECH),
        "sha256": {f.name: fold.digest(f) for f in (spice, lef)},
    }
    (dest / f"{profile}.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=SCRATCH / "cells")
    p.add_argument("--profile", choices=FAMILIES, default=LIBRARY)
    args = p.parse_args()
    build(args.out.resolve(), args.profile)
