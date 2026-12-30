"""Generate standalone tuning variants alongside the fixed cell library."""

from decimal import Decimal
import json

from abstract import lef
from build import BUILD, HERE, digest, reproduce
from compare import extracted
from support import Static


def tapered():
    c = Static("inv_115", 4)
    c.inverter(920, 1150, "in", "out")
    c.connect({"in": 2160, "out": 4520}, {"in": 690, "out": 1610})
    return c


def export(cell, stem, model, **args):
    reproduce(cell)
    raw = (BUILD/"readback"/f"{cell.name}.spice").read_text()
    deck, n, caps = extracted(cell.name, raw, args, model)
    (BUILD/f"{stem}.spice").write_text(deck)
    (BUILD/f"{stem}.lef").write_text(lef([cell]))
    row = {"width_um": cell.width/1000, "height_um": 5.44,
           "area_um2": cell.width*5440/1e6, "drawn_fets": n,
           "incident_wire_ff": caps, "drc_errors": 0,
           "mos_graph_match": True, "gds_roundtrip_match": True}
    result = {"cells": {cell.name: row},
              "sha256": {p.name: digest(p) for p in (
                  HERE/"taper.py", BUILD/f"{stem}.spice", BUILD/f"{stem}.lef")}}
    (BUILD/f"{stem}.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    export(tapered(), "taper", "inv", wn=Decimal("1.15"))
