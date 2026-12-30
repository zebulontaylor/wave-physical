"""Place shared launch latches between mirrored dots and capture at the outer edges."""

import json

from surfing.registered_route.place import (DX, DY, Strip, assign_banks, capture, check_output,
                                           folded_launch, grid, template)

END, MIDDLE = 4, 6
HD_ROWS = 2*END + MIDDLE


def launch(strip, core):
    """Assign clock groups to banks, then assign their bits to driver locations."""
    graph = strip.graph
    tx, groups = {}, [[] for _ in range(8)]
    for i in range(64):
        a, b = [core.pin(pin) for pin, io in graph["nets"][f"d{i}"].items() if io == "input"]
        tx[i] = a, b
        gate = graph["cells"][f"xl{i}"][1]["GATE_N"]
        groups[int(gate.removeprefix("lc"))].append(i)
    slots = [(side, row) for side in (-1, 1) for row in (0, 1, 4, 5)]
    half = sum(strip.width(name) for name in ("xinv0", "xl0", "xboost0"))
    pitch = strip.sites//8
    if pitch < 2*half+2:
        raise ValueError("insufficient launch strip width")
    centres = [pitch*i+pitch//2 for i in range(8)]
    banks = dict.fromkeys(centres, slots)
    clocks = []
    for arm, centre, order in assign_banks(strip, tx, groups, banks, half):
        clocks.append((f"xlc{arm}", centre))
        for i, (side, row) in order:
            site = centre
            for name in (f"xinv{i}", f"xl{i}", f"xboost{i}"):
                width = strip.width(name)
                strip.put(name, site-width if side < 0 else site, row, side < 0)
                site += side*width
            # Use a block port near each input inverter to avoid routing the
            # upstream source across a full dot before reaching the latch.
            x = strip.x+(centre+side*4)*DX
            y = strip.y+row*DY+1020
            strip.ports[f"ext{i}"] = "met3", x-400, y-150, x+400, y+150
    for row, banks in ((2, (2, 3)), (3, (0, 1))):
        targets = clocks.copy() if row == 2 else []
        for bank in banks:
            xs = [core.pin(pin)[0] for pin, io in graph["nets"][f"spine{bank}"].items()
                  if io == "input"]
            centre = (sum(xs)//len(xs)-strip.x)//DX
            sign = 1 if bank % 2 else -1
            targets.extend([(f"xk{bank}_sp0", centre+sign*70),
                            (f"xk{bank}_sp1", centre+sign*35),
                            (f"xspine{bank}", centre)])
        strip.drivers(row, sorted(targets, key=lambda t: t[1]))


def receivers(strip, core, mirror, lower):
    """Mirror the dot capture placement about the same axes as the two cores."""
    sites, _, die = grid(strip.graph, HD_ROWS, tile=True)
    # The cropped layout gives each half slightly less width than a dot.
    local_sites = min(sites//2, grid(strip.graph, 0)[0])
    height = die[1]
    for col in range(2):
        bank = 2*lower+col
        local = Strip(strip.graph, strip.x, 0, local_sites, END)
        capture(local, core, height, bank=bank, mirror=mirror if col else None)
        for name, (x, y, orient) in local.cells.items():
            if col:
                x = 2*mirror-x-strip.width(name)*DX
            row = END-1-y//DY if lower else y//DY
            strip.put(name, (x-strip.x)//DX, row, (orient in ("FN", "S")) ^ bool(col))
        for name, (layer, a, b, c, d) in local.ports.items():
            if col:
                a, c = 2*mirror-c, 2*mirror-a
            if lower:
                b, d = height-d, height-b
            strip.ports[name] = layer, a, b, c, d


def tile_layout(source, graph):
    folded = graph["profile"] == "folded"
    sites, half, die = grid(graph, HD_ROWS, tile=True)
    core = template(source, graph, sites, 2*half+(0 if folded else 4))
    x, y, _, n, _ = core.rows[0]
    x, y, n = map(int, (x, y, n))
    # The original square source has four empty rows above the upper dots.
    # Insert the shared bank at the mirror axis, below the first upper cell.
    split = y+2*half*DY
    if any(b >= y+4*half*DY for _, b, _ in core.instances.values()):
        raise ValueError("custom cell outside the mirrored dot rows")
    mirror = (core.pin("xrx0:q")[0]+core.pin("xrx10:q")[0])//2
    if mirror % DX:
        raise ValueError("mirror axis is off the site grid")
    core.instances = {k: (a, b+(END+(MIDDLE if b >= split else 0))*DY, o)
                      for k, (a, b, o) in core.instances.items()}
    low = Strip(graph, x, y, n, END)
    middle = Strip(graph, x, split+END*DY, n, MIDDLE)
    high = Strip(graph, x, y+(4*half+END+MIDDLE)*DY, n, END)
    if folded:
        folded_launch(middle, core, tile=True)
    else:
        launch(middle, core)
    receivers(low, core, mirror, True)
    receivers(high, core, mirror, False)
    cy = middle.y+MIDDLE*DY//2+1020
    core.ports = {"clk": ("met3", mirror-400, cy-150, mirror+400, cy+150),
                  "clear": ("met3", die[0]-800, cy-150, die[0], cy+150)}
    for strip in (low, middle, high):
        strip.check()
        core.instances.update(strip.cells)
        core.ports.update(strip.ports)
    if core.ports.keys() != graph["ports"].keys() or core.instances.keys() != graph["cells"].keys():
        raise ValueError("register placement does not cover the tile graph")
    core.fixed = set(core.instances)
    return core


def placement(source, graph):
    return END, MIDDLE, END, tile_layout(source, graph).tcl()


def check_layout(source, path):
    graph = json.loads((path/"graph.json").read_text())
    layout = tile_layout(source, graph)
    _, half, die = grid(graph, HD_ROWS, tile=True)
    bands = [("unithd", END), ("unithddbl", half), ("unithd", MIDDLE),
             ("unithddbl", half), ("unithd", END)]
    return check_output(path, graph, layout, bands, die)
