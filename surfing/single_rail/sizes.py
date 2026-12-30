"""Drive choices for data gates after the initial mapping."""

import re


SIZES = {
    f"{family}_1": (f"{family}_2", f"{family}_4")
    for family in ("and2", "nand2", "nor2", "xor2", "xnor2", "a22oi", "o22ai", "inv", "maj3")
}
BASE = {kind: base for base, choices in SIZES.items() for kind in choices}


def write_library(out, liberty):
    """Write small.lib for timing and proof after edits. Return areas in µm² by master."""
    from . import map as mapper

    kinds = mapper.DATA_LOGIC | mapper.DELAYS
    header, *blocks = re.split(r'(?=^    cell \(")', liberty.read_text(), flags=re.M)
    cells = {block.split('"')[1].removeprefix(mapper.PREFIX): block for block in blocks}
    missing = kinds - cells.keys()
    if missing:
        raise ValueError(f"missing Liberty cells {sorted(missing)}")
    areas = {}
    for kind in sorted(kinds):
        area, = re.findall(r"^        area\s*:\s*([\d.]+);", cells[kind], re.M)
        areas[kind] = float(area)
        if areas[kind] <= 0:
            raise ValueError(f"invalid area for {kind}")
    (out / "small.lib").write_text(header + "".join(cells[k] for k in areas) + "\n}\n")
    return areas
