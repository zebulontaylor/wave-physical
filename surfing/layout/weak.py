"""Extract reduced-drive inverters for existing four-site timing-chain slots."""

from decimal import Decimal
import json

from abstract import lef, macro
from build import BUILD, HERE, HEIGHT, digest, reproduce
from compare import extracted
from support import Static


def weak(width_nm):
    c = Static(f"inv_{width_nm//10:03d}", 4)
    c.inverter(920, width_nm, "in", "out")
    c.connect({"in": 2160, "out": 4520}, {"in": 690, "out": 1610})
    return c


def main():
    support = HERE/"support.lef"
    cells, decks, rows = [], [], {}
    for width in (550, 500):
        c = weak(width)
        if macro(c).replace(c.name, "inv") not in support.read_text():
            raise ValueError(f"{c.name} changed the inv routing abstract")
        reproduce(c)
        raw = (BUILD/"readback"/f"{c.name}.spice").read_text()
        deck, n, caps = extracted(c.name, raw, {"wn": Decimal(width)/1000}, "inv")
        cells.append(c)
        decks.append(deck)
        rows[c.name] = {
            "width_um": c.width/1000, "height_um": HEIGHT/1000,
            "area_um2": c.width*HEIGHT/1e6, "drawn_fets": n,
            "incident_wire_ff": caps, "pin_centres_nm": c.pins,
            "drc_errors": 0, "mos_graph_match": True, "gds_roundtrip_match": True,
        }
    (BUILD/"weak.spice").write_text("".join(decks))
    (BUILD/"weak.lef").write_text(lef(cells))
    report = {"cells": rows, "sha256": {p.name: digest(p) for p in (
        HERE/"weak.py", support, BUILD/"weak.lef", BUILD/"weak.spice")}}
    (BUILD/"weak.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
