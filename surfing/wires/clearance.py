"""Check met2 cell edges against the fixed SKY130 power grid before pin access."""

from collections import defaultdict
import json
import math
from pathlib import Path
import re


def cell_edges(lef):
    """Return met2 rectangles close to either rail, in integer DEF nanometres."""
    result = {}
    for cell, body in re.findall(r"^MACRO (\w+)\s+(.*?)^END \1$", lef, re.M | re.S):
        width, height = (round(float(x) * 1000) for x in
                         re.search(r"SIZE (\S+) BY (\S+)", body).groups())
        edges = []
        for label, segment in re.findall(r"\b(PIN \w+|OBS)\s+(.*?)\n +END\b", body, re.S):
            for layer in segment.split("LAYER met2")[1:]:
                for box in re.findall(r"RECT (\S+) (\S+) (\S+) (\S+) ;", layer.split("LAYER ")[0]):
                    a, b, c, d = (round(float(v) * 1000) for v in box)
                    # The fixed met2 patch extends 185 nm from the rail.
                    # The SKY130 met2 spacing for these widths is 140 nm.
                    if min(b, height - d) < 185 + 140:
                        edges.append((label, a, b, c, d))
        result[cell] = width, height, edges
    return result


def check(lef, placement):
    """Count affected pins once, even if several pin rectangles overlap."""
    if "UNITS DISTANCE MICRONS 1000 ;" not in placement:
        raise ValueError("expected nanometre DEF")
    cells = cell_edges(lef)
    patches = defaultdict(list)
    pattern = r"NEW met2 370 \+ SHAPE DRCFILL \( (\d+) (\d+) \) \( (\d+) (\d+) \)"
    for left, y, right, end_y in re.findall(pattern, placement):
        if y != end_y:
            raise ValueError("unexpected vertical PDN fill")
        patches[int(y)].append((int(left), int(right)))
    if not patches:
        raise ValueError("missing fixed met2 PDN patches")
    instances = re.findall(r" - (\w+) (\w+) \+ (?:PLACED|FIXED) \( (\d+) (\d+) \) (N|FS|S|FN) ;",
                           placement)
    if len(instances) != int(re.search(r"^COMPONENTS (\d+) ;", placement, re.M)[1]):
        raise ValueError("incomplete placement")
    violations = {}
    for inst, master, x, y, orient in instances:
        x, y = int(x), int(y)
        width, height, edges = cells[master]
        for label, a, b, c, d in edges:
            if orient in ("S", "FN"):
                a, c = width - c, width - a
            if orient in ("S", "FS"):
                b, d = height - d, height - b
            for rail in (y, y+height):
                for left, right in patches[rail]:
                    dx = max(left - (x+c), x+a - right, 0)
                    dy = max(y+b - rail - 185, rail - 185 - (y+d), 0)
                    distance = math.hypot(dx, dy)
                    if distance < 140:
                        key = f"{inst}:{label}"
                        violations[key] = min(violations.get(key, 140), round(distance, 3))
    return dict(instances=len(instances), patches=sum(map(len, patches.values())),
                required_nm=140, violations_nm=violations)


if __name__ == "__main__":
    result = check(Path("cells.lef").read_text(), Path("placed.def").read_text())
    Path("clearance.json").write_text(json.dumps(result, indent=2) + "\n")
    if result["violations_nm"]:
        raise SystemExit("met2 edge conflicts with the power grid, see clearance.json")
