"""Generate the no-FAST relay and AND with the folded row template."""

from argparse import ArgumentParser
from dataclasses import replace
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.cell_shrink import fold

SOURCE = HERE / "source.spice"
MASTERS = ("sbuf_static", "sand_static")


def draw_and(pair, width):
    """Keep both driver pairs in a ten-site row with a separate gt landing."""
    cell = fold.Cell(pair.name, width)
    cell.tap(fold.TAP)
    signals = tuple(pin for pin in pair.ports if pin != "vdd")
    gates, contacts = [], []
    for kind in ("n", "p"):
        edge, y = fold.ACTIVE_Y[kind], fold.GATE_Y[kind]
        for p, left, right, neighbor in fold.coordinates(pair.rows[kind]):
            dev = p.device
            inner = edge - dev.width if kind == "p" else edge + dev.width
            cell.rect(kind+"diff", left, min(edge, inner), right, max(edge, inner))
            cell.gate(p.x, min(y, edge), max(y, edge))
            cell.pad("poly", p.x, y, 135, 165)
            cell.pad("pc", p.x, y)
            gates.append((p.x, y, dev.g))
            if not p.share_left:
                contacts.append((kind, left, dev.width, p.left))
            w = min(dev.width, neighbor.device.width) if neighbor else dev.width
            if kind == "p" and p.right == "gt":
                # The first PMOS pair shares a short drain between two
                # supply contacts. Bring it down to the next clear track.
                drain_y = fold.diffusion_contact(cell, kind, right, w, False)
                cell.wire("li", right, drain_y, right, 3740)
                cell.rect("li", 1065, 3575, right+85, 3905)
                cell.contact(1150, 3740)
            else:
                contacts.append((kind, right, w, p.right))
    terminals = fold.terminals(cell, pair.rows, contacts, gates, signals)
    terminals["gt"].insert(1, (1150, 3740))
    # The outer PMOS contact needs 125 nm of diffusion beyond its
    # centre. This leaves 180 nm of well around the rightmost drain.
    cell.rects = [
        (layer, x, y, min(end, width-180) if layer == "pdiff" else end, top)
        for layer, x, y, end, top in cell.rects
    ]
    return cell, terminals, signals


def synthesize(name):
    if name not in MASTERS:
        raise ValueError(f"Unknown cell {name}")
    ports, devices = fold._flatten(fold._read([SOURCE]), name, {})
    width, _, rows = fold.candidates(devices, False)[0]
    if name == "sbuf_static":
        # Widen the first diffusion pair by 50 nm to align the second
        # output contact with the metal grid inside the eight-site row.
        rows = {
            kind: [replace(p, x=p.x + (50 if i else 0)) for i, p in enumerate(row)]
            for kind, row in rows.items()
        }
    pair = fold.Placement(name, ports, devices, rows)
    draw = fold.draw if name == "sbuf_static" else draw_and
    cell, terminals, signals = draw(pair, width)
    return pair, cell, fold.route(cell, terminals, signals)


def build(dest):
    fixture = dest / "access"
    fixture.mkdir(parents=True, exist_ok=False)
    cells, decks, abstracts = [], [], []
    records = {}
    for name in MASTERS:
        pair, cell, stats = synthesize(name)
        pins = fold.directions(pair)
        fold.reproduce(cell, dest)
        extracted = (dest / "readback" / f"{name}.spice").read_text()
        deck, caps = fold.checked_deck(pair, extracted)
        fold.invoke(name, fold.access(cell).script(), fixture)
        cells.append(cell)
        decks.append(deck)
        abstracts.append(fold.macro(cell, pins))
        records[name] = dict(
            ports=pair.ports, directions=pins, pin_centres_nm=cell.pins,
            width_um=cell.width / 1000, height_um=fold.HEIGHT / 1000,
            area_um2=cell.width * fold.HEIGHT / 1e6,
            drawn_fets=sum(map(len, pair.rows.values())), logical_fets=len(pair.devices),
            route=stats, incident_wire_ff=caps, tcl_sha256=fold.digest(dest / f"{name}.tcl"),
            drc_errors=0, access_drc_errors=0, gds_roundtrip_match=True, mos_graph_match=True,
        )
        print(name, cell.width // 460, "sites", flush=True)
    abutment = fold.generate.abut(cells, dest)
    spice, lef = dest / "static.spice", dest / "static.lef"
    spice.write_text("".join(decks))
    lef.write_text("VERSION 5.8 ;\n" + "".join(abstracts) + "END LIBRARY\n")
    report = dict(
        profile="static", cells=records, abutment=abutment,
        schematic_sha256=fold.digest(SOURCE), tech_sha256=fold.digest(fold.TECH),
        sha256={p.name: fold.digest(p) for p in (spice, lef)},
    )
    (dest / "static.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    build(parser.parse_args().dest.resolve())
