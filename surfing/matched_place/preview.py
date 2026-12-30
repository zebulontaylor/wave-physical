"""Generate DEF coordinates for SPICE prediction before routing."""

import re

from surfing.compact_route.matched import prepare
from surfing.grouping.group import Placement
from surfing.wires.report import digest
from .profile import BASE, BUILD


PREVIEW = BUILD/"matched_place/dot4_matched"


def coordinates(path):
    tcl = (path/"placement.tcl").read_text()
    orient = dict(R0="N", MX="FS", MY="FN", R180="S")
    positions = {n: (x, y, orient[o]) for n, x, y, o in re.findall(
        r"^  (\w+) (\d+) (\d+) (\w+) (?:FIRM|PLACED)$", tcl, re.M)}

    def replace(match):
        x, y, o = positions[match[2]]
        return f"{match[1]}{x} {y} ) {o} ;"

    pattern = r"( - (\w+) \w+ \+ (?:PLACED|FIXED) \( )\d+ \d+ \) \w+ ;"
    text = re.sub(pattern, replace, (BASE/"placed.def").read_text())
    (path/"placed.def").write_text(text)
    if Placement(path).tcl() != tcl:
        raise ValueError("coordinates differ between preview and routing input")
    print(digest(path/"placement.tcl"))


if __name__ == "__main__":
    prepare(PREVIEW, BASE)
    coordinates(PREVIEW)
