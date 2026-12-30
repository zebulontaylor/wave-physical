"""Move the parallel drive cells to the raised SKY130 pin grid."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
sys.path.insert(0, str(SURF / "layout"))

from surfing.drive.draw import Sized, draw
from surfing.drive.extract import check_neighbors, extract
from surfing.drive.resize import OPS
from surfing.layout import build as layout
from surfing.layout.cells import HEIGHT, GATES
from surfing.layout.raised import Raised
from surfing.wires.clearance import cell_edges

BUILD = SURF.parent / "build/surfing/drive/raised"


class RaisedSized(Sized, Raised):
    # Keep Sized.diffusion for the folded buffer input while the raised
    # layout controls input tracks and the fast bus.
    evaluation = Raised.evaluation
    drive = Raised.drive


def geometry(op, tier):
    base = draw(op, tier)
    c = RaisedSized(base.name, base.width)
    c.buffer = op == "sbuf"
    rails = GATES[op]
    extra = 920 + 460*(tier-1) + (1380 if c.buffer else 0)
    for pairs, output in zip(rails, ("yt", "yf"), strict=True):
        c.tap(345)
        nets = [pairs] if op == "smaj" else rails
        inputs = sorted({pin for stack in nets for pair in stack for pin in pair})
        c.evaluation(pairs, dict(zip(inputs, (540, 1220, 1830, 2330))))
        f = 920+920*len(pairs)
        c.drive(f, output)
        c.extend(f, tier-1)
        c.offset += 6440+920*len(pairs)+extra
    if c.offset != c.width:
        raise ValueError(f"width mismatch for {c.name}")
    c.offset = 0
    for net, (x, y) in c.pins.copy().items():
        if y in (1830, 2330):
            target = {1830: 1900, 2330: 2580}[y]
            c.rect("m2", x-140, y-190, x+140, target+190)
            c.labels[net] = "m2", x, target
            c.pins[net] = x, target
    return c


def clearance(c):
    margins = {}
    for metal, limit in (("m1", 380), ("m2", 325)):
        edges = [min(b, HEIGHT-t) for layer, _, b, _, t in c.rects
                 if layer == metal and b > 0 and t < HEIGHT]
        margins[metal] = min(edges)
        if margins[metal] < limit:
            raise ValueError(f"{c.name} {metal} clearance {margins[metal]} nm")
    return margins


def access(c):
    for y in (0, HEIGHT):
        c.rect("m1", 0, y-240, c.width, y+240)
        c.rect("m2", 0, y-185, c.width, y+185)
    for x, y in c.pins.values():
        c.pad("v2", x, y, 140, 140)
        c.pad("m3", x, y, 370, 165)
    return c


def run(abstract_only):
    checks = BUILD / "access"
    checks.mkdir(parents=True, exist_ok=True)
    cells = {(op, tier): geometry(op, tier) for op in OPS for tier in (2, 3, 4)}
    text = layout.lef(cells.values())
    edges = cell_edges(text)
    for c in cells.values():
        if edges[c.name] != (c.width, HEIGHT, []):
            raise ValueError(f"metal 2 edge conflict on {c.name}")
        print(c.name, c.width, clearance(c), flush=True)
    (BUILD / "raised.lef").write_text(text)
    if abstract_only:
        return
    library, rows = [], {}
    for (op, tier), c in cells.items():
        layout.reproduce(c, BUILD)
        model, devices, caps = extract(op, tier, (BUILD / f"{c.name}.spice").read_text())
        if set(model.splitlines()[0].split()[2:]) | {"vss"} != set(c.labels):
            raise ValueError(f"pin mismatch on {c.name}")
        library.append(model)
        layout.invoke(c.name, access(geometry(op, tier)).script(), checks)
        rows[c.name] = dict(width_um=c.width/1000, area_um2=c.width*HEIGHT/1e6,
                            fingers=devices, capacitors=caps, drc_errors=0, access_errors=0,
                            clearance_nm=clearance(c),
                            geometry_sha256=sha256(c.script().encode()).hexdigest())
        print(c.name, devices, caps, flush=True)
    (BUILD / "raised.spice").write_text("".join(library))
    info = dict(technology_sha256=layout.digest(layout.TECH),
                library_sha256=layout.digest(BUILD / "raised.spice"),
                lef_sha256=layout.digest(BUILD / "raised.lef"),
                abutment=check_neighbors(layout, list(cells.values()), False, BUILD), cells=rows)
    (BUILD / "raised.json").write_text(json.dumps(info, indent=2)+"\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--abstract-only", action="store_true")
    mode.add_argument("--price", type=Path, help="estimate the gate area from a source route")
    args = parser.parse_args()
    if args.price:
        from surfing.drive.report import plan
        # The raised and original masters have the same widths in sites.
        base = layout.lef([draw(op, tier) for op in OPS for tier in (2, 3, 4)])
        grids = [cell_edges(text) for text in (base, (HERE / "raised.lef").read_text())]
        if {k: b[:2] for k, b in grids[0].items()} != {k: b[:2] for k, b in grids[1].items()}:
            raise ValueError("raised cell dimensions changed")
        result = dict(plan(args.price), raised_sha256=layout.digest(HERE / "raised.lef"))
        print(json.dumps(result, indent=2))
    else:
        run(args.abstract_only)
