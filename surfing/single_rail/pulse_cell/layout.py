"""Draw a single-rail pulse relay on the SKY130 HD row grid, in nm."""

from argparse import ArgumentParser
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from surfing.cell_shrink import fold
from abstract import rect
from surfing.layout.compare import read, flatten, match

NAME = "pulse_relay"
H = 2720
W = 5060
PINS = {
    "D": ("li", (1030, 1020, 1270, 1415)),
    "E": ("m1", (1450, 1030, 1770, 1350)),
    "FAST": ("li", (2880, 1020, 3430, 1415)),
    "X": ("m1", (3885, 390, 4175, 920)),
}
LAYERS = {"li": "li1", "m1": "met1", "m2": "met2"}


def make():
    # Replace the double-height rails from the shared drawing primitive
    # with HD strips on both local interconnect and metal 1.
    c = fold.Cell(NAME, W)
    c.rects.clear()
    c.labels["vdd"] = ("m1", 200, H)
    c.rect("nwell", 0, 1300, W, H)
    for y in (0, H):
        c.rect("m1", 0, y-240, W, y+240)
        c.rect("li", 0, y-85, W, y+85)
    for kind, y, rail in (("p", 550, 0), ("n", 2170, H)):
        c.pad(kind+"sd", 325, y, 145, 215)
        c.pad(kind+"sc", 325, y)
        c.wire("li", 325, rail, 325, y+(80 if rail == 0 else -80))
        c.contact(325, rail)

    # D and E form the discharge stack. FAST and g cross both rows.
    gates = ((1150, 1250, "D"), (1630, 1250, "E"), (3000, 1250, "FAST"), (4260, 1220, "g"))
    for x, y, name in gates:
        c.gate(x, 270, y if name in ("D", "E") else H-270)
        c.pad("poly", x, y, 135, 165)
        c.pad("pc", x, y)
        if name == "g":
            c.contact(x, y)
        elif name == "E":
            c.rect("li", 1440, 1020, 1775, 1415)
            c.pad("mcon", 1610, 1190)
            c.rect("m1", *PINS["E"][1])
            c.label("E", "m1", 1610, 1190)
        else:
            c.rect("li", *PINS[name][1])
            c.label(name, "li", x, y)
    # Lengthen only the NMOS assist channel to limit the inactive output bias.
    c.rect("poly", 2750, 140, 3250, 845)
    strips = (("n", 920, 1860, 650), ("n", 2600, 3400, 420), ("n", 4030, 4490, 650),
              ("p", 2770, 3230, 650), ("p", 4030, 4490, 900))
    for kind, x0, x1, width in strips:
        bottom = 270 if kind == "n" else H-270-width
        c.rect(kind+"diff", x0, bottom, x1, bottom+width)
        y = 430 if kind == "n" else H-430
        for x in (x0, x1):
            c.rect(kind+"diff", x-145, bottom, x+145, bottom+width)
            c.wire("li", x, y-80, x, y+80)
            c.pad(kind+"dc", x, y)
            if kind == "p":
                c.pad(kind+"dc", x, y-360)
                c.wire("li", x, y, x, y-440)
    for x, y, rail in ((920, 430, 0), (4490, 430, 0), (2770, 2290, H), (4490, 2290, H)):
        c.wire("li", x, y, x, rail)
        c.contact(x, rail)
    c.wire("li", 2600, 430, 2600, 680)
    c.contact(2600, 680)
    c.wire("m1", 2600, 680, 2600, H)

    # Local interconnect ties the assist source to the output inverter.
    c.wire("li", 3400, 430, 4030, 430)
    c.wire("li", 3810, 430, 3810, 2290)
    c.wire("li", 3810, 2290, 4030, 2290)
    c.rect("li", 3725, 345, 4115, 845)
    c.rect("li", 3725, 1765, 4115, 2375)
    c.contact(4030, 680)
    c.rect("m1", *PINS["X"][1])
    c.label("X", "m1", 4030, 680)

    # The dynamic node crosses the boost supply on metal 2.
    c.wire("li", 1860, 430, 1860, 680)
    c.contact(1860, 680)
    c.wire("li", 3230, 2290, 3230, 2040)
    c.contact(3230, 2040)
    # Shift the dynamic node off the E access track before running up to M2.
    c.wire("m1", 1860, 680, 2070, 680)
    c.wire("m1", 2070, 680, 2070, 1870)
    c.wire("m1", 4260, 1220, 4260, 1870)
    for x in (2070, 3230, 4260):
        c.via(x, 1870)
    c.wire("m1", 3230, 1870, 3230, 2040)
    c.wire("m2", 2070, 1870, 4260, 1870)
    return c


def abstract(cell):
    """Expose HD supply rails and signal windows over the fabricated metal."""
    lines = ["VERSION 5.8 ;", f"MACRO {NAME}", "  CLASS CORE ;", "  ORIGIN 0 0 ;",
             f"  SIZE {W/1000:.3f} BY {H/1000:.3f} ;", "  SYMMETRY X Y ;", "  SITE unithd ;"]
    shapes = {layer: {tuple(box) for l, *box in cell.rects if l == layer} for layer in LAYERS}
    for name, (layer, box) in PINS.items():
        direction = "OUTPUT" if name == "X" else "INPUT"
        # The contact pad on X lies entirely inside the output pin.
        left, bottom, right, top = box
        shapes[layer] = {b for b in shapes[layer]
                         if not (left <= b[0] and bottom <= b[1] and b[2] <= right and b[3] <= top)}
        lines.extend([f"  PIN {name}", f"    DIRECTION {direction} ;", "    USE SIGNAL ;",
                      "    PORT", f"      LAYER {LAYERS[layer]} ;", rect(box),
                      "    END", f"  END {name}"])
    for name, y, use in (("VGND", 0, "GROUND"), ("VPWR", H, "POWER")):
        lines.extend([f"  PIN {name}", "    DIRECTION INOUT ;", "    SHAPE ABUTMENT ;",
                      f"    USE {use} ;"])
        for layer, dy in (("li", 85), ("m1", 240)):
            box = (0, y-dy, W, y+dy)
            shapes[layer].remove(box)
            lines.extend(["    PORT", f"      LAYER {LAYERS[layer]} ;", rect(box), "    END"])
        lines.append(f"  END {name}")
    lines.append("  OBS")
    for layer, boxes in shapes.items():
        lines.append(f"    LAYER {LAYERS[layer]} ;")
        lines.extend(rect(b) for b in sorted(boxes))
    lines.extend(["  END", f"END {NAME}", "END LIBRARY", ""])
    return "\n".join(lines)


def extract(text):
    """Verify each device, including the long assist gate, against the source."""
    source = read((HERE / "source.spice").read_text())
    raw = read(text)
    body = raw[NAME][2]
    raw[NAME] = [], {}, [row for row in body if row[0][0].startswith("x")]
    ports = [*PINS, "vdd"]
    bound = {p.lower(): p.lower() for p in ports} | {"vss": "0"}
    mapping = match(list(flatten(source, NAME)), list(flatten(raw, NAME)), bound)
    mapping.update({p.lower(): p for p in ports})
    lines = [" ".join([".subckt", NAME, *ports])]
    caps = defaultdict(Decimal)
    for tokens, params in body:
        inst, *nodes, model = tokens
        if model == "0":
            continue
        nodes = [mapping[n] for n in nodes]
        if inst.startswith("c"):
            for node in nodes:
                caps[node] += Decimal(model[:-1])
        lines.append(" ".join([inst.upper(), *nodes, model, *(f"{k}={v}" for k, v in params.items())]))
    return "\n".join(lines + [".ends", ""]), {k: float(v) for k, v in sorted(caps.items())}


def access(cell, dest):
    """Land the four signal vias simultaneously on the HD tracks."""
    fixture = deepcopy(cell)
    for x in (1150, 2990):
        fixture.pad("m1", x, 1190, 145, 145)
        fixture.pad("mcon", x, 1190)
    for x, y in ((1610, 1190), (3910, 510)):
        fixture.pad("m1", x, y, 160, 130)
        fixture.pad("m2", x, y, 130, 160)
        fixture.pad("v1", x, y, 130, 130)
    folder = dest / "access"
    folder.mkdir()
    fold.invoke(NAME, fixture.script(), folder)


def abut(dest):
    """Check a mirrored four-cell fixture with the HD supply rails touching."""
    (dest / "bounds.json").write_text(json.dumps({NAME: [W, H]}))
    deck = fold.TECH.parent / "sky130.lydrc"
    with (dest / "klayout.log").open("w") as log:
        for args in ([HERE / "abut.py"], [deck, "-rd", "input=abut.gds", "-rd",
                                         "topcell=abut", "-rd", "output=abut.lyrdb"]):
            subprocess.run(["klayout", "-b", "-r", *args], cwd=dest, check=True,
                           stdout=log, stderr=subprocess.STDOUT)
    report = ET.parse(dest / "abut.lyrdb")
    if not report.findall("categories/category") or report.find("items") is None or report.findall("items/item"):
        raise ValueError("Check abut.lyrdb for mirrored array DRC")
    return dict(instances=4, items=0, deck_sha256=fold.digest(deck),
                implant_bridge_nm2=json.loads((dest / "implant_nm2.json").read_text()))


def build(dest):
    dest.mkdir(parents=True, exist_ok=False)
    cell = make()
    fold.reproduce(cell, dest)
    access(cell, dest)
    deck, caps = extract((dest / "readback" / f"{NAME}.spice").read_text())
    lef, spice = dest / f"{NAME}.lef", dest / f"{NAME}.spice"
    spice.write_text(deck)
    lef.write_text(abstract(cell))
    info = dict(ports=[*PINS, "vdd"], width_um=W/1000, height_um=H/1000,
                area_um2=W*H/1e6, incident_wire_ff=caps, gds_roundtrip_match=True,
                mos_graph_match=True, drc_errors=0, access_drc_errors=0, abutment=abut(dest),
                tcl_sha256=fold.digest(dest / f"{NAME}.tcl"),
                sha256={p.name: fold.digest(p) for p in (spice, lef, HERE / "source.spice")})
    (dest / f"{NAME}.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    build(parser.parse_args().dest.resolve())

