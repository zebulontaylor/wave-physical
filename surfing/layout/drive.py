"""Keep the inverter's pin and routing metal while increasing the active widths."""

from decimal import Decimal
import json

from abstract import lef
from build import BUILD, HERE, digest
from support import Static, static
from taper import export


def drive():
    c = Static("inv_130", 4)
    # Move the well boundary down to enclose the 2.60 µm PMOS.
    c.rects[0] = "nwell", 0, 2250, c.width, 5440
    for kind, width, y0, y1 in (("n", 1300, 360, 1660), ("p", 2600, 2480, 5080)):
        c.rect(kind+"diff", 920, y0, 1380, y1)
        c.diffusion(kind, 920, width, True)
        c.diffusion(kind, 1380, width)
    c.gate(1150, 360, 5080)
    c.rect("poly", 785, 1995, 1225, 2325)
    c.poly_contact(920, 2160)
    c.terminal("in", 920, 2160)
    c.wire("li", 1380, 520, 1380, 4920)
    c.terminal("out", 1380, None)
    c.connect({"in": 2160, "out": 4520}, {"in": 690, "out": 1610})
    return c


if __name__ == "__main__":
    c = drive()
    if lef([c]).replace("inv_130", "inv") != lef([static("inv")]):
        raise ValueError("inverter abstract changed")
    export(c, "drive", "inv", wn=Decimal("1.30"))
    path = BUILD/"drive.json"
    row = json.loads(path.read_text())
    row["sha256"]["drive.py"] = digest(HERE/"drive.py")
    path.write_text(json.dumps(row, sort_keys=True, indent=2)+"\n")
