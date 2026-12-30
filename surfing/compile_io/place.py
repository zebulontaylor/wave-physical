"""Place a compiled core between generated launch and capture banks."""

import json
import os
import re
from copy import copy, deepcopy
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from surfing.compile import emit
from surfing.compile_route import route
from surfing.compile_route.place import NoFit
from surfing.pack_rows.place import MARGIN
from surfing.registered_route import audit
from surfing.registered_route.place import (
    DX,
    DY,
    Strip,
    check_output,
    drive_cost,
    match,
    pack,
)
from surfing.wires import build, clearance, report

from . import interface as io


def shelves(sites, blocks):
    """Fit ordered (target, width, height, contents) blocks, preserving tap gaps."""
    starts, row, height, line, used = [], 0, 0, [], 2
    for block in sorted(blocks):
        target, width, tall, contents = block
        if width + 4 > sites:
            raise NoFit(f"bank requires {width + 4} sites but rows have only {sites}")
        if used + width + 2 > sites:
            starts.append((row, line))
            row, height, line, used = row + height, 0, [], 2
        line.append((width, target - 2, contents))
        height = max(height, tall)
        used += width + 2
    if not line:
        raise ValueError("empty I/O strip")
    starts.append((row, line))
    result = []
    for y, line in starts:
        offsets = pack(sites - 4, [(w, t) for w, t, _ in line])
        result.extend((left + 2, y, contents) for left, (_, _, contents) in zip(offsets, line, strict=True))
    return row + height, result


def banks(core, attached):
    """Project the actual transmitter, spine and receiver pins onto the two strips."""
    graph, groups = attached["graph"].copy(), attached["banks"]
    x, y, _, sites, _ = core.rows[0]
    x, y, sites = map(int, (x, y, sites))
    cells = graph["cells"]

    def width(name):
        return graph["widths"][graph["physical_kinds"][name]]

    def pins(net):
        targets = [core.pin(pin) for pin in graph["nets"][net] if pin.split(":")[0] in core.instances]
        if not targets:
            raise ValueError(f"missing custom target on {net}")
        return targets

    def centre(points):
        return (mean(a for a, b in points) - x) / DX

    def neighbor(net, direction):
        found = [p.split(":")[0] for p, r in graph["nets"][net].items() if r == direction]
        if len(found) != 1:
            raise ValueError(f"ambiguous boundary connection on {net}")
        return found[0]

    tx, inputs, outputs, launches = {}, {}, {}, []
    for bank in groups["launch"]:
        (root,) = [name for name in bank if cells[name][0] == "clkbuf_4"]
        chains = []
        for latch in bank:
            kind, conn = cells[latch]
            if kind != "dlxtn_1":
                continue
            inv, boost = neighbor(conn["D"], "output"), neighbor(conn["Q"], "input")
            inputs[cells[inv][1]["A"]] = inv
            tx[boost] = pins(cells[boost][1]["Y"])
            chains.append((inv, latch, boost))
        target = centre([p for chain in chains for p in tx[chain[-1]]])
        launches.append((target, root, chains))

    def launch_plan(columns):
        blocks = []
        for target, root, chains in launches:
            n = min(len(chains), columns)
            pitch = max(sum(map(width, c)) for c in chains) + 2
            height = ceil(len(chains) / n) + 1
            blocks.append((target, n * pitch - 2, height, (root, chains, n, pitch, height)))
        return shelves(sites, blocks)

    # Compare one and two columns per clock arm. Wider banks shorten the local
    # clock but sometimes force an extra shelf on narrower cores.
    height, launch = min(map(launch_plan, (1, 2)), key=lambda p: p[0])
    spine_height, spines = shelves(
        sites, [(centre(pins(cells[b[-1]][1]["Y"])), sum(map(width, b)), 1, b) for b in groups["spine"]]
    )
    captures = []
    for bank in groups["capture"]:
        (root,) = [name for name in bank if cells[name][0] == "clkbuf_4"]
        leaves = {}
        for flop in bank:
            kind, conn = cells[flop]
            if kind != "dfxtp_1":
                continue
            leaf = neighbor(conn["CLK"], "output")
            leaves.setdefault(leaf, []).append((centre(pins(conn["D"])), flop))
            outputs[conn["Q"]] = flop
        pairs = []
        for leaf, loads in leaves.items():
            inv = neighbor(cells[leaf][1]["A"], "output")
            pairs.append((mean(a for a, b in loads), inv, leaf, [k for t, k in sorted(loads)]))
        target = mean(p[0] for p in pairs)
        span = sum(width(k) for _, _, _, loads in pairs for k in loads) + 2 * (len(pairs) - 1)
        clocks = [root] + [k for _, inv, leaf, _ in pairs for k in (inv, leaf)]
        size = max(span, sum(map(width, clocks)) + 2 * (len(clocks) - 1))
        captures.append((target, size, 2, (root, sorted(pairs), size)))
    cap_height, capture = shelves(sites, captures)
    # Each band starts and ends on VSS. An odd custom grid therefore
    # needs a blank double-height row before the capture band.
    rows = len(core.rows) + len(core.rows) % 2
    bottom, top = 2 * ceil((height + spine_height) / 2), 2 * ceil(cap_height / 2)
    minimum = ceil(graph["cell_area_um2"] / (sites * build.SITE * graph["target_utilization"]))
    bottom += 2 * max(0, minimum - rows - (top + bottom) // 2)
    low = Strip(graph, x, y, sites, bottom)
    high = Strip(graph, x, y + DY * (bottom + 2 * rows), sites, top)

    for left, level, (root, chains, n, pitch, h) in launch:
        first = bottom - spine_height - level - h
        mid = first + h // 2
        low.put(root, left + (pitch - width(root) // 2 if n == 2 else pitch // 4), mid)
        # Face the latch inputs toward their shared clock buffer. Place
        # each whole launch chain in one slot to keep both local nets short.
        slots = [
            (left + c * pitch, r, n == 2 and c == 0)
            for r in range(first, first + h)
            if r != mid
            for c in range(n)
        ][: len(chains)]
        costs = {}
        for chain in chains:
            for slot in slots:
                a, r, flip = slot
                dx = width(chain[-1]) // 4
                # Subtract the shift so this point and the core pins use
                # the same coordinates before translating the custom rows.
                point = x + (a + (dx if flip else pitch - 2 - dx)) * DX, y + (r - bottom) * DY + DY // 2
                costs[chain, slot] = drive_cost(point, tx[chain[-1]])
        for chain, (a, r, flip) in zip(match(chains, slots, costs), slots, strict=True):
            for cell in reversed(chain) if flip else chain:
                low.put(cell, a, r, flip)
                a += width(cell)
    for left, level, chain in spines:
        for cell in chain:
            low.put(cell, left, bottom - level - 1)
            left += width(cell)
    for left, r, (root, pairs, size) in capture:
        cursor, clocks = left, [(root, size / 2)]
        for i, (_, inv, leaf, loads) in enumerate(pairs):
            start = cursor
            for j, flop in enumerate(loads):
                high.put(flop, cursor, r, j == 0 and len(loads) > 1)
                cursor += width(flop)
            target = (start + cursor) / 2 - left
            clocks.extend([(leaf, target), (inv, target + (1 if i else -1) * width(inv))])
            cursor += 2
        clocks.sort(key=lambda pair: pair[1])
        offsets = pack(size, [(width(k), t) for k, t in clocks])
        for (cell, _), a in zip(clocks, offsets, strict=True):
            high.put(cell, left + a, r + 1)
    low.check()
    high.check()
    edge = round(1000 * graph["core_um"])
    total = edge + (bottom + top + 2 * (rows - len(core.rows))) * DY
    die = edge + 2 * MARGIN, total + 2 * MARGIN
    for strip, ports, edge_y in [(low, inputs, 0), (high, outputs, die[1] - 485)]:
        if len(ports) > sites:
            raise NoFit("more data ports than met2 tracks on one edge")
        for port, cell in sorted(ports.items()):
            strip.port(port, (strip.cells[cell][0] - x) // DX + width(cell) // 2, edge_y)
    other = sorted(graph["ports"].keys() - inputs.keys() - outputs.keys())
    for i, port in enumerate(other):
        yy = 680 * round((i + 1) * die[1] / ((len(other) + 1) * 680)) + 340
        low.ports[port] = "met3", 0, yy - 150, 800, yy + 150
    layout = copy(core)
    layout.instances = {k: (a, b + bottom * DY, o) for k, (a, b, o) in core.instances.items()}
    layout.instances.update(low.cells | high.cells)
    layout.ports = low.ports | high.ports
    layout.fixed = set(layout.instances)
    if layout.fixed != cells.keys() or layout.ports.keys() != graph["ports"].keys():
        raise ValueError("bank placement does not cover the generated interface")
    layout.graph = graph
    graph.update(
        core_um=[edge / 1000, total / 1000],
        hd_rows=[bottom, top],
        source_placement_sha256=sha256(core.tcl().encode()).hexdigest(),
    )
    bands = [("unithd", bottom), ("unithddbl", rows), ("unithd", top)]
    return layout, bands, die


def floorplan(layout, bands):
    """Recreate the legal grid from HD and double-height rows, starting each on VSS."""
    x, y, _, sites, _ = layout.rows[0]
    width, height = layout.graph["core_um"]
    description = " ".join(f"{site} {DY if site == 'unithd' else 2 * DY} {n}" for site, n in bands)
    return f"""initialize_floorplan -site unithd -die_area {{0 0 {width + 20:.3f} {height + 20:.3f}}} \\
    -core_area {{10 10 {width + 10:.3f} {height + 10:.3f}}}
set block [ord::get_db_block]
foreach row [$block getRows] {{odb::dbRow_destroy $row}}
foreach lib [[ord::get_db] getLibs] {{
    foreach site [$lib getSites] {{set sites([$site getName]) $site}}
}}
set y {y}
set r 0
foreach {{site height count}} {{{description}}} {{
    for {{set i 0}} {{$i < $count}} {{incr i}} {{
        set orient [expr {{$i % 2 == 0 ? "R0" : "MX"}}]
        odb::dbRow_create $block ROW_$r $sites($site) {x} $y $orient HORIZONTAL {sites} 460
        incr r
        incr y $height
    }}
}}
"""


def views(path, core, graph):
    """Keep the compiler's physical custom masters. Add only the used HD cells."""
    logic = emit.library(graph["profile"], emit.ARITY)
    controls = sorted(set(core.graph["counts"]) - set(emit.ARITY))
    support = emit.library("narrow", controls)
    alternate = logic if "sxor3" in core.graph["counts"] else None
    build.write_inputs(
        path,
        deepcopy(core.graph),
        graph["target_utilization"],
        logic,
        support,
        alternate=alternate,
        support_names=controls,
    )
    lef = [(path / "cells.lef").read_text().rstrip().removesuffix("END LIBRARY")]
    lib = [(path / "logic.lib").read_text().rstrip().removesuffix("}")]
    hd = Path(os.environ["SKY130HD"]) / "sky130hd_std_cell.lef"
    pdk = hd.read_text()
    graph["hd_lef_sha256"] = report.digest(hd)
    for kind, pins in io.PINS.items():
        master = io.HD + kind
        if master not in graph["counts"]:
            continue
        macro = build.macro_text(pdk, master)
        size = r"SIZE\s+(\S+)\s+BY\s+(\S+)"
        w, h = map(float, re.search(size, macro).groups())
        if (
            abs(w - 0.46 * graph["widths"][master]) > 1e-6
            or h != 2.72
            or "SITE unithd ;" not in macro
            or not set(pins) <= set(re.findall(r"\bPIN (\w+)", macro))
        ):
            raise ValueError(f"unexpected HD footprint or pins on {master}")
        lef.append(re.sub(size, r"SIZE \1 BY \2", macro))
        lib.append(f"cell ({master}) {{ area : {w * h:.6f};")
        for pin in pins:
            role = "output" if pin == pins[-1] else "input"
            lib.append(f" pin ({pin}) {{ direction : {role}; }}")
        lib.append("}")
    (path / "cells.lef").write_text("\n".join(lef) + "\nEND LIBRARY\n")
    (path / "logic.lib").write_text("\n".join(lib) + "\n}\n")
    lines = ["module wave_tile(" + ", ".join(sorted(graph["ports"])) + ");"]
    lines.extend(f"{role} {port};" for port, role in sorted(graph["ports"].items()))
    lines.extend(f"wire {net};" for net in sorted(graph["nets"].keys() - graph["ports"].keys()))
    for name, (_, conn) in sorted(graph["cells"].items()):
        args = ", ".join(f".{pin}({net})" for pin, net in sorted(conn.items()))
        lines.append(f"{graph['physical_kinds'][name]} {name} ({args});")
    (path / "graph.v").write_text("\n".join(lines) + "\nendmodule\n")


def prepare(path, d, layout):
    """Write all inputs for compile_route.execute without running OpenROAD."""
    source = route.placement_report(layout)
    attached = io.attach(d, layout.graph)
    mixed, bands, die = banks(layout, attached)
    graph = mixed.graph
    path.mkdir(parents=True)
    views(path, layout, graph)
    route.write(path / "graph.json", graph)
    (path / "source.spice").write_text("\n".join(attached["devices"].values()) + "\n")
    (path / "floorplan.tcl").write_text(floorplan(mixed, bands))
    (path / "placement.tcl").write_text(mixed.tcl())
    rows = sum(n for site, n in bands)
    area = round(
        source["sites_per_row"]
        * sum(n * (1 if site == "unithd" else 2) for site, n in bands)
        * build.SITE
        / 2,
        4,
    )
    summary = {
        "design": graph["design"],
        "profile": graph["profile"],
        "counts": graph["counts"],
        "physical_cells": len(graph["cells"]),
        "rows": rows,
        "hd_rows": graph["hd_rows"],
        "sites_per_row": source["sites_per_row"],
        "cell_area_um2": graph["cell_area_um2"],
        "occupied_um2": dict(source["occupied_um2"], boundary=graph["boundary_area_um2"]),
        "placed_core_area_um2": area,
        "utilization": round(graph["cell_area_um2"] / area, 7),
        "die_um": [v / 1000 for v in die],
        "ports": len(graph["ports"]),
        "spines": graph["spines"],
        "depth": graph["depth"],
        "sink_pins": sum(len(n) - 1 for n in graph["nets"].values()),
        "unloaded": sorted(k for k, n in graph["nets"].items() if len(n) == 1),
        "bank_counts": {k: len(v) for k, v in attached["banks"].items()},
        "sha256": {f.name: report.digest(f) for f in path.iterdir()},
    }
    route.write(path / "preflight.json", summary)
    return graph


def validate(path, d, layout):
    """Rebuild all placements and views, check rail access and bind every routed pin."""
    from surfing.readout import registered

    from . import bench

    with TemporaryDirectory() as scratch:
        folder = Path(scratch) / "expected"
        graph = prepare(folder, d, layout)
        for f in folder.iterdir():
            if (path / f.name).read_bytes() != f.read_bytes():
                raise ValueError(f"changed registered input {f.name}")
    summary = json.loads((path / "preflight.json").read_text())
    routed = build.check_source(path, require_route=True)
    inputs = json.loads((path / "inputs.json").read_text())
    for key, expected in {**inputs, **routed["sha256"]}.items():
        if not key.startswith("sky130hd.") and report.digest(path / key) != expected:
            raise ValueError(f"changed registered route file {key}")
    attached = io.attach(d, layout.graph)
    mixed, bands, die = banks(layout, attached)
    measured = check_output(path, graph, mixed, bands, die)
    text = (path / "placed.def").read_text()
    rails = audit.supplies(text)
    clear = clearance.check((path / "cells.lef").read_text(), text)
    if clear != json.loads((path / "clearance.json").read_text()):
        raise ValueError("different metal clearance report")
    names, _ = registered.terminals(graph, attached["devices"])
    _, annotation = bench.extracted(path, graph, names, attached["devices"])
    if (
        clear["violations_nm"]
        or clear["instances"] != summary["physical_cells"]
        or measured["placed_core_area_um2"] != summary["placed_core_area_um2"]
        or routed["placed_core_area_um2"] != summary["placed_core_area_um2"]
        or routed["routed_nets"] != len(graph["nets"]) - len(summary["unloaded"])
        or routed["sink_pins"] != summary["sink_pins"]
        or annotation["connected_pins"] != sum(len(c) for _, c in graph["cells"].values())
        or not annotation["coupled"]
    ):
        raise ValueError("incomplete registered placement, clearance or annotation")
    summary.update(
        rails=rails,
        annotation=annotation,
        clearance=clear,
        results_sha256=report.digest(path / "results.json"),
    )
    summary.update(
        {
            k: routed[k]
            for k in (
                "routed",
                "router_violations",
                "routed_nets",
                "statistics",
                "wire_length_um",
                "sha256",
                "openroad",
            )
        }
    )
    return summary
