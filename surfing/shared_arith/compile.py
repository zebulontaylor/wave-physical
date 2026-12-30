"""Compile either arithmetic cell with routed pins, extraction and array checks."""

import argparse
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF/"autocell"))
import draw
import generate
import place
import route

sys.path.insert(0, str(SURF/"cell_shrink"))
import fold

# Each strip alternates diffusion and gate names. Keep the parity crossbar
# between the output drivers so each carry selector sees a nearby sum drain.
STRIPS = {
    "n": (
        "kt v1 nt u0 kt fast vdd fast sf gf vss gf nt u1 vss ct v1 bt u0 af gf at u1 bf v1",
        "v0 bf u0 at gt af u1 bt v0 cf vss u1 nf gt vss gt st fast vdd fast kf u0 nf v0 kf",
    ),
    "p": (
        "v1 fast vdd v1 pt0 u0 kt gf pt1 u1 vdd gf sf",
        "u1 fast vdd gf gt fast vdd fast gf gt vdd fast u0",
        "st gt vdd u1 pf1 gt kf u0 pf0 v0 vdd fast v0",
    )
}


def order(devices, kind):
    """Fit the strips to 480 nm gate pitch and the 460 nm contact grid."""
    remaining = [d for d in devices if d.kind == kind]
    row = []
    x = 1210 if kind == "n" else 1670
    for strip in STRIPS[kind]:
        left, *seq = strip.split()
        share = False
        for gate, right in zip(seq[::2], seq[1::2], strict=True):
            device, = [d for d in remaining if {d.d, d.s} == {left, right} and d.g == gate]
            remaining.remove(device)
            if row:
                step = 480 if row[-1].device.width == device.width else 690
                x += step if share else 1150
            # Preserve room for LI to escape both the poly contact and
            # the diffusion near the midpoint between adjacent gates.
            phase = x % 460 - 230
            if phase < -170:
                x += -170 - phase
            elif -60 < phase < 60:
                x += 60 - phase
            elif phase > 170:
                x += 290 - phase
            row.append(place.Placed(device, x, left, right, share))
            left, share = right, True
    if remaining:
        raise ValueError(f"Unplaced devices {remaining}")
    return row


def connect(cell, terminals, ports):
    """Replan only nets touching a collision and preserve the other pin sites."""
    graph, reserved, pads, access = route._grid(cell, terminals)
    nets = sorted(terminals, key=lambda k: (-len(terminals[k]), k))
    history, use = Counter(), Counter()
    used, pins, paths = {}, {}, {}
    for i in range(120):
        for name in nets:
            old = used.get(name, set())
            if i and not any(use[p] > 1 for p in old):
                continue
            use.subtract(old)
            cost = history.copy()
            for point, count in use.items():
                if count:
                    cost[point] += (2400+i*240)*count
            pins.pop(name, None)
            available = {p for p in access if all(p[2] != y or abs(p[1]-x) >= 1040
                                                 for x, y in pins.values())}
            wires, pin, _ = route._plan(graph, reserved, available, [name], ports, cost, 0)
            paths[name] = wires
            pins.update(pin)
            used[name] = {p for edge in wires for p in edge}
            use.update(used[name])
        conflicts = {p for p, count in use.items() if count > 1}
        if not conflicts:
            edges = [edge for n in nets for edge in paths[n]]
            return route._draw(cell, pads, edges, pins) | {"passes": i+1}
        for p in conflicts:
            history[p] += 1900
        nets = nets[1:]+nets[:1]
    raise ValueError(f"Unrouted crossings {sorted(conflicts)}")


def compile_cell(paths, name, params, *, pitch, paired):
    if (name, params, pitch, paired) != ("sfa", {}, 480, False):
        raise ValueError("Expected sfa at 480 nm")
    ports, devices = place._flatten(place._read(paths), name, params)
    rows = {kind: order(devices, kind) for kind in STRIPS}
    placement = place.Placement(name, ports, devices, rows)
    cell, terminals, signals = draw.transistors(placement, reach=230)
    return placement, cell, 0, connect(cell, terminals, signals), False


def majority_source():
    rail = (SURF/"lean/rail.spice").read_text().replace("w=1.4", "w=1.2")
    return (SURF/"and.spice").read_text() + rail + (HERE/"majority.spice").read_text()


def compile_majority(paths, name, params, *, pitch, paired):
    if (name, params, pitch, paired) != ("smaj", {}, 480, False):
        raise ValueError("Expected smaj at 480 nm")
    path, = paths
    placement, cell, stats = fold.synthesize(path, name)
    return placement, cell, 0, stats, False


def source():
    return (SURF/"and.spice").read_text()+"\n"+(HERE/"sfa.spice").read_text()


def settings():
    """Use ten internal tracks and two M3 landing rows for this cell only."""
    stack = ExitStack()
    stack.enter_context(patch.dict(draw.GATE_Y, n=2070, p=2610))
    tracks = (540, 1020, 1570, 2100, 2600, 3060, 3520, 3980, 4440, 4900)
    stack.enter_context(patch.object(route, "TRACKS", tracks))
    stack.enter_context(patch.object(route, "ACCESS", {1020:1020, 3060:3060}))
    stack.enter_context(patch.object(generate, "compile_cell", compile_cell))
    return stack


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--factored", action="store_true", help="build the separate majority cell")
    args = parser.parse_args()
    if args.factored:
        with patch.object(generate, "compile_cell", compile_majority):
            generate.generate("factored", majority_source(), {"smaj": {}}, pitch=480, out=args.out)
    else:
        with settings():
            generate.generate("shared", source(), {"sfa": {}}, pitch=480, out=args.out)
