"""Extract the drive variants in Magic and check four-terminal connectivity."""
from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing.drive.draw import BUILD, HEIGHT, draw
from surfing.drive.resize import OPS
from surfing.layout import compare
from surfing.layout.cells import checks


def schematic():
    """Express each MOS multiplier as total width for connectivity matching."""
    body = []
    for line in (HERE / "strong.spice").read_text().replace("\n+", " ").splitlines():
        if line.startswith("M"):
            (name, d, g, s, b, model), params = compare.split(line)
            prefix = name[1]
            if (model != f"sky130_fd_pr__{prefix}fet_01v8__model" or params["l"] != "0.15"
                    or params["m"] != "{strength}" or b != ("0" if prefix == "n" else "vdd")):
                raise ValueError(line)
            line = f"X{name} {d} {g} {s} {prefix}dev w={{{params['w']}*strength}}"
        body.append(line)
    return compare.read((SURF / "and.spice").read_text() +
                        (SURF / "cells/dual.spice").read_text() + "\n".join(body))


def extract(op, tier, text):
    name = f"{op}_x{tier}"
    ref = schematic()
    model = "drive_" + op
    expected = compare.flatten(ref, model, {"strength": Decimal(tier)})
    return verify(name, text, ref[model][0], expected)


def verify(name, text, pins, expected):
    """Check an extracted cell against its flattened four-terminal MOS graph."""
    layout = compare.read(text)
    _, _, parts = layout[name]
    devices = [item for item in parts if item[0][0].startswith("x")]
    layout[name] = [], {}, devices
    actual = compare.flatten(layout, name)
    ground = "vss" if "vss" in text else "0"
    mapping = compare.match(compare.combine_parallel(expected), compare.combine_parallel(actual),
                            {pin: pin for pin in pins} | {ground: "0"})
    # Preserve every finger's extracted junction area and perimeter.
    lines = [" ".join([".subckt", name, *pins])]
    caps = 0
    for (identifier, *nets, value), args in parts:
        if identifier.startswith("c"):
            if value == "0":
                continue
            if not re.fullmatch(r"[0-9.]+f", value):
                raise ValueError(value)
            caps += 1
        elif set(args) != {"l", "w", "as", "ps", "ad", "pd"}:
            raise ValueError(args)
        lines.append(" ".join([identifier.upper(), *(mapping[k] for k in nets), value,
                               *(f"{k}={v}" for k, v in args.items())]))
    return "\n".join([*lines, ".ends", ""]), len(devices), caps


def check_neighbors(layout, cells, reuse, folder=BUILD):
    rules = layout.TECH.parent / "sky130.lydrc"
    report = folder / "abut.lyrdb"
    if not reuse:
        (folder / "bounds.json").write_text(json.dumps(
            {c.name: [c.width, HEIGHT] for c in cells}))
        report.unlink(missing_ok=True)
        with (folder / "klayout.log").open("w") as log:
            for command in ([SURF / "layout/abut.py"],
                            [rules, "-rd", "input=abut.gds", "-rd", "topcell=abut",
                             "-rd", "output=abut.lyrdb"]):
                subprocess.run(["klayout", "-b", "-r", *command], cwd=folder, stdout=log,
                               stderr=subprocess.STDOUT, check=True)
    root = ElementTree.parse(report)
    if (root.find("items") is None or root.findall("items/item")
            or not root.findall("categories/category")):
        raise ValueError(f"check {report}")
    return dict(klayout=subprocess.check_output(["klayout", "-v"], text=True).strip(),
                instances=4*len(cells), items=0, rules_sha256=sha256(rules.read_bytes()).hexdigest(),
                implant_bridge_nm2=json.loads((folder / "implant_nm2.json").read_text()))


def run(reuse=False):
    # The layout generator uses local imports. Pass the drive build directory
    # to each invocation so its baseline views never get overwritten.
    sys.path.insert(0, str(SURF / "layout"))
    from surfing.layout import build as layout

    readback = BUILD / "readback"
    readback.mkdir(parents=True, exist_ok=True)
    cells, library, drawings = {}, [], []
    for op in OPS:
        for tier in (2, 3, 4):
            cell = draw(op, tier)
            drawings.append(cell)
            name = cell.name
            reload = f"scalegrid 1 2\ndrc off\ngds read ../{name}.gds\nload {name}\n" + checks()
            for folder, script in ((BUILD, cell.script()), (readback, reload)):
                if not reuse:
                    layout.invoke(name, script, folder)
                if (folder / f"{name}.tcl").read_text() != script:
                    raise ValueError(f"outdated geometry {name}")
                log = folder / f"{name}.log"
                message = log.read_text()
                if not ("Total DRC errors found: 0" in message and "exttospice finished." in message):
                    raise ValueError(f"check {log}")
            original = (BUILD / f"{name}.spice").read_text()
            if original != (readback / f"{name}.spice").read_text():
                raise ValueError(f"{name} changed after GDS readback")
            model, devices, caps = extract(op, tier, original)
            library.append(model)
            cells[name] = dict(width_um=cell.width/1000, area_um2=cell.width*HEIGHT/1e6,
                               fingers=devices, capacitors=caps, drc_errors=0,
                               geometry_sha256=sha256(cell.script().encode()).hexdigest())
            print(name, cells[name]["area_um2"], devices, caps, flush=True)
    (BUILD / "sized.spice").write_text("".join(library))
    (BUILD / "sized.lef").write_text(layout.lef(drawings))
    info = dict(magic=re.search(r"Magic [\d.]+ revision \d+", message).group(),
                technology_sha256=sha256(layout.TECH.read_bytes()).hexdigest(),
                library_sha256=sha256((BUILD / "sized.spice").read_bytes()).hexdigest(),
                lef_sha256=sha256((BUILD / "sized.lef").read_bytes()).hexdigest(),
                abutment=check_neighbors(layout, drawings, reuse), cells=cells)
    (BUILD / "layout.json").write_text(json.dumps(info, indent=2) + "\n")


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--reuse", action="store_true", help="check existing Magic and KLayout outputs")
    run(p.parse_args().reuse)
