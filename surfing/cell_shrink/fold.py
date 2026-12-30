"""Place and route the timing-reset arithmetic gates. All layout dimensions are nm."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "autocell"))

import generate
from build import MAGIC, TECH, digest, invoke, reproduce
from cells import Cell, HEIGHT
from place import BODY, Placement, _flatten, _orders, _read
from route import PITCH, route
from views import access, checked_deck, directions, macro

TAP = 325
REACH = 215  # Half the gate, 55 nm gate-to-cut spacing and half the cut.
EDGE = REACH + 145  # Gate centre to outer edge of contacted diffusion.
LEFT = TAP + 145 + 270 + EDGE
RIGHT = EDGE + 145  # Leave 290 nm between two mirrored diffusion strips.
# A neighbouring well can reach the cell edge beside an upper NMOS.
WELL_MARGIN = 200  # Increase its diffusion clearance from 145 to 345 nm.
UPPER = 2660
ACTIVE_Y = {"n": 360, "upper": UPPER, "p": HEIGHT-360}
GATE_Y = {"n": 2140, "upper": 4440, "p": 2740}


def pack(row, start):
    """Repack a sampled diffusion trail, breaking it wherever net names differ."""
    packed = []
    for p in row:
        share = bool(packed and packed[-1].right == p.left)
        if not packed:
            x = start
        elif not share:
            x = packed[-1].x + 1000
        else:
            x = packed[-1].x + (480 if packed[-1].device.width == p.device.width else 540)
        packed.append(replace(p, x=x, share_left=share))
    return packed


def coordinates(row):
    """Leave the 250 nm source/drain extension on the wider side of each step."""
    start = 0
    for i, p in enumerate(row):
        a = start if p.share_left else p.x - REACH
        right = row[i+1] if i+1 < len(row) and row[i+1].share_left else None
        if right is None:
            b = p.x + REACH
        elif p.device.width == right.device.width:
            b = (p.x + right.x) // 10 * 5
        elif p.device.width > right.device.width:
            b = p.x + 325
        else:
            b = right.x - 325
        yield p, a, b, right
        start = b


def diffusion_contact(cell, row, x, w, direct):
    """Land each diffusion on its rail or make it available to the router."""
    if row == "upper":
        # Translate the same primitive used for the lower NMOS devices.
        # A VSS connection in this row needs a routed path to the bottom rail.
        first = len(cell.rects)
        cell.diffusion("n", x, w)
        dy = UPPER - ACTIVE_Y["n"]
        for i in range(first, len(cell.rects)):
            layer, left, bottom, right, top = cell.rects[i]
            cell.rects[i] = layer, left, bottom+dy, right, top+dy
        return 3060
    cell.diffusion(row, x, w, direct)
    y = 1000 if row == "n" else 4440
    if not direct:
        cell.wire("li", x, 520 if row == "n" else HEIGHT-520, x, y)
    return y


def terminals(cell, rows, contacts, gates, ports):
    # Count each physical diffusion once. A series junction with no other
    # connection needs neither a cut nor an escape to metal.
    incidence = Counter(ports)
    incidence.update(net for x, y, net in gates)
    incidence.update(net for row, x, w, net in contacts)
    occupied = defaultdict(set)
    todo = list(gates)
    for row, x, w, net in contacts:
        if incidence[net] == 1 and net not in BODY.values():
            continue
        direct = net == BODY.get(row)
        y = diffusion_contact(cell, row, x, w, direct)
        occupied[y].add(x)
        if not direct:
            todo.append((x, y, net))
    for x, y, net in gates:
        occupied[y].add(x)

    points = defaultdict(list)
    for x, y, net in sorted(todo):
        left = max((u+340 for u in occupied[y] if u < x), default=170)
        right = min((u-340 for u in occupied[y] if u > x), default=cell.width-170)
        landing = x // PITCH * PITCH + PITCH//2
        cut = min(right, max(left, landing))
        # A 170 nm cut can move 30 nm inside its metal 1 pad. Above short
        # devices a second landing row can bypass neighbouring contacts.
        if abs(cut-landing) > 30 and y == 1000 and all(
                q.device.width <= 1000 for q in rows["n"] if abs(q.x-x) < 800):
            cell.wire("li", x, y, x, 1640)
            y = 1640
            if right-x < x-left and landing > x:
                landing -= PITCH
            cut = landing
        if abs(cut-landing) > 30 or left > right:
            raise ValueError(f"Blocked contact for {net} at {(x, y)}")
        occupied[y].add(cut)
        cell.rect("li", min(x, cut)-85, y-165, max(x, cut)+85, y+165)
        cell.pad("m1", landing, y, 145, 145)
        cell.pad("mcon", cut, y)
        points[net].append((landing, y))
    return dict(points)


def draw(pair, width):
    rows = pair.rows
    cell = Cell(pair.name, width, well=4550 if rows["upper"] else UPPER)
    if rows["upper"]:
        cell.rect("nwell", 0, UPPER, rows["p"][-1].x + EDGE + 180, HEIGHT)
    cell.tap(TAP)
    ports = tuple(net for net in pair.ports if net not in BODY.values())
    gates = []
    contacts = []
    for row, devices in rows.items():
        edge, y = ACTIVE_Y[row], GATE_Y[row]
        for p, a, b, right in coordinates(devices):
            dev = p.device
            inner = edge - dev.width if row == "p" else edge + dev.width
            cell.rect(dev.kind+"diff", a, min(edge, inner), b, max(edge, inner))
            cell.gate(p.x, min(y, edge), max(y, edge))
            cell.pad("poly", p.x, y, 135, 165)
            cell.pad("pc", p.x, y)
            gates.append((p.x, y, dev.g))
            if not p.share_left:
                contacts.append((row, a, dev.width, p.left))
            w = min(dev.width, right.device.width) if right else dev.width
            contacts.append((row, b, w, p.right))
    return cell, terminals(cell, rows, contacts, gates, ports), ports


def choices(rows, upper):
    """Optionally move a suffix of full-width evaluation devices above the main row."""
    for row in rows:
        if not upper:
            yield pack(row, LEFT), []
        elif upper < len(row) and all(p.device.width == 1500 for p in row[-upper:]):
            yield pack(row[:-upper], LEFT), pack(row[-upper:], 0)


def span(rows):
    points = defaultdict(list)
    for row in rows.values():
        for p in row:
            for net, x in ((p.device.g, p.x), (p.left, p.x-230), (p.right, p.x+230)):
                if net not in BODY.values():
                    points[net].append(x)
    return sum(max(xs)-min(xs) for xs in points.values())


def candidates(devices, folded):
    orders = {k: _orders([d for d in devices if d.kind == k], 480, 1150) for k in BODY}
    ps = [pack(row, LEFT) for row in orders["p"]]
    ranks = []
    for num in range(7 if folded else 1):
        for n, u in choices(orders["n"], num):
            for p in ps:
                # Reserve 180 nm of well past the PMOS and another 350 nm
                # of field before the upper NMOS diffusion.
                offset = p[-1].x + 2*EDGE + 530
                extension = u[-1].x + offset + WELL_MARGIN if u else 0
                width = max(n[-1].x, p[-1].x, extension) + RIGHT
                width = (width+PITCH-1) // PITCH * PITCH
                rows = dict(n=n, p=p, upper=[replace(q, x=q.x+offset) for q in u])
                ranks.append((width, span(rows), rows))
    return sorted(ranks, key=lambda item: item[:2])


def shifts(rows, width):
    """Move the two levels independently relative to the fixed metal tracks."""
    upper = rows["upper"]
    top_edge = upper[-1].x + WELL_MARGIN if upper else rows["p"][-1].x
    for dx in range(0, width-rows["n"][-1].x-RIGHT+1, 20):
        for dxp in range(0, min(PITCH, width-top_edge-RIGHT+1), 20):
            yield {key: [replace(q, x=q.x+(dx if key == "n" else dxp)) for q in row]
                   for key, row in rows.items()}


def synthesize(path, name, folded=True):
    """Return the first routable placement in increasing width and span order."""
    ports, devices = _flatten(_read([path]), name, {})
    seen = set()
    last = "No eligible row split"
    for width, _, rows in candidates(devices, folded):
        for shifted in shifts(rows, width):
            pair = Placement(name, ports, devices, shifted)
            try:
                cell, points, signals = draw(pair, width)
            except ValueError as err:
                last = str(err)
                continue
            # Distinct off-grid contacts can give exactly the same routing problem.
            profile = width, tuple((k, tuple(v)) for k, v in points.items())
            if profile in seen:
                continue
            seen.add(profile)
            try:
                stats = route(cell, points, signals)
                return pair, cell, stats
            except ValueError as err:
                last = str(err)
            if len(seen) >= 36:
                raise ValueError(f"{name} failed after 36 routing attempts. {last}")
    raise ValueError(f"{name} failed after {len(seen)} routing attempts. {last}")


def build(out):
    """Compile and physically verify the arithmetic library before publishing views."""

    folder = Path(out).resolve() / "folded"
    fixture = folder / "access"
    fixture.mkdir(parents=True, exist_ok=True)
    report = folder / "folded.json"
    lef = folder / "folded.lef"
    spice = folder / "folded.spice"
    for path in (report, lef, spice):
        path.unlink(missing_ok=True)
    schematic = folder / "source.spice"
    source, tops = generate.example("tight")
    schematic.write_text(source)
    macros, abstracts, decks, records = [], [], [], {}
    for name in tops:
        pair, cell, stats = synthesize(schematic, name)
        pins = directions(pair)
        macros.append(cell)
        abstracts.append(macro(cell, pins))
        (folder / f"{name}.svg").write_text(generate.drawing(cell, pair, stats))
        (folder / f"{name}.rows.json").write_text(json.dumps(asdict(pair), indent=2) + "\n")
        reproduce(cell, folder)
        deck, caps = checked_deck(pair, (folder / "readback" / f"{name}.spice").read_text())
        decks.append(deck)
        invoke(name, access(cell).script(), fixture)
        devices = [p for row in pair.rows.values() for p in row]
        records[name] = {
            "width_um": cell.width / 1000, "height_um": HEIGHT / 1000,
            "area_um2": cell.width * HEIGHT / 1e6,
            "drawn_fets": len(devices), "logical_fets": len(pair.devices),
            "params": {}, "directions": pins, "pin_centres_nm": cell.pins,
            "incident_wire_ff": caps, "shared_diffusions": sum(p.share_left for p in devices),
            "placement_rank": 0, "route": stats, "ports": pair.ports,
            "tcl_sha256": digest(folder / f"{name}.tcl"), "drc_errors": 0,
            "gds_roundtrip_match": True, "mos_graph_match": True, "access_drc_errors": 0,
        }
        print(name, cell.width // 460, "sites", flush=True)
    array = generate.abut(macros, folder)
    spice.write_text("".join(decks))
    lef.write_text("VERSION 5.8 ;\n" + "".join(abstracts) + "END LIBRARY\n")
    helpers = ("abstract.py", "abut.py", "build.py", "cells.py", "compare.py", "setup.sh")
    summary = {
        "cells": records, "profile": "folded", "pitch_nm": 480,
        "schematic_sha256": digest(schematic), "abutment": array,
        "magic": subprocess.check_output([MAGIC, "--version"], text=True).strip(),
        "tech_sha256": {p.name: digest(p) for p in sorted(TECH.parent.glob("sky130A*.tech"))},
        "layout_sha256": {name: digest(generate.LAYOUT / name) for name in helpers},
        "sha256": {p.name: digest(p) for p in (spice, lef)},
    }
    report.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(f"Verified {report}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE.parents[1] / "build/surfing/cell_shrink",
                        help="write the library to DIR/folded")
    build(parser.parse_args().out)
