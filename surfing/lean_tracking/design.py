"""Measure the first dot of the trimmed tile with independent threshold offsets."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.lean import connected, family
from surfing.lean_ocv.offsets import alter, verify
from surfing.tile.measure import graph

BUILD = family.BUILD.parent / "lean_tracking"
PROFILE = "inset_gds"
CASES = {
    "nominal": (0, 0),
    "slow_data": (25, -25),
    "fast_data": (-25, 25),
    "co_slow": (25, 25),
    "co_fast": (-25, -25),
}


def project_dot(tile, dot, column):
    """Slice one ten-bit dot out of row 0 and renumber its whole fan-in."""
    if column not in (0, 1):
        raise ValueError("Expected one column of the two-column tile")
    g = tile["graph"]
    pins = g["outputs"][10 * column : 10 * (column + 1)]
    cone = set(pins)
    for n in reversed(g["nodes"]):
        if n["id"] in cone:
            cone.update(n["args"])
    ids = {old: i for i, old in enumerate(sorted(cone))}
    original = [g["input_bits"][i] for i in g["inputs"] if i in cone]
    expected = [i if i < 16 else i + 16 * (column + 1) for i in dot["graph"]["input_bits"]]
    if original != expected:
        raise ValueError("Incorrect transmitter alias mapping")
    nodes = [
        dict(n, id=ids[n["id"]], args=[ids[x] for x in n["args"]])
        for n in g["nodes"]
        if n["id"] in cone
    ]
    result = dict(dot["graph"], nodes=nodes, outputs=[ids[p] for p in pins])
    if connected.design.shorten(result) != dot["graph"]:
        raise ValueError("Removing the four terminal relays must recover cut2 dot4")
    return result, ids


def nominal(period=480, wn=0.95, *, tile_words=None, column=0):
    tile = connected.circuit("tail3_w095", period)
    dot = connected.circuit("dot4_cut2", period)
    g, _ = project_dot(tile, dot, column)
    words = []
    if tile_words is None:
        tile_words = tile["source"]["words"]
    for w in tile_words:
        local = (w & 0xFFFF) | ((w >> (16 * (column + 1))) & 0xFFFF0000)
        if graph.reference("dot4", local) != (graph.reference("tile", w) >> (10 * column)) & 1023:
            raise ValueError("Input projection changed the selected dot")
        words.append(local)
    d = connected.fused.design(
        "dot4",
        graph_obj=g,
        corner="tt",
        period=period,
        wn=wn,
        spine_builder=connected.fused.tapered,
        by_output=True,
        words=words,
        energy=True,
    )
    d["deck"] = d["deck"].replace('.include "parity.spice"', '.include "keeper.spice"')
    d["libs"] = dot["libs"]
    return connected.design.drive(connected.design.prune(d), 70)


def transistors(d):
    """List each actual data and timing MOS. The sign is positive for NMOS."""
    cells = {}
    for sub in family.cells(**family.PROFILES[PROFILE])["dual.spice"].split(".subckt ")[1:]:
        fets = {}
        for line in sub.split(".ends")[0].splitlines():
            if line.startswith("M"):
                name, _, _, _, _, model, *_ = line.lower().split()
                fets[name] = {
                    "sky130_fd_pr__nfet_01v8__model": 1,
                    "sky130_fd_pr__pfet_01v8__model": -1,
                }[model]
        cells[sub.split()[0]] = fets
    inverter = {"xn.mfet": 1, "xp.mfet": -1}
    tap = {
        "xn1.mfet": 1,
        "xn2.mfet": 1,
        "xp1.mfet": -1,
        "xp2.mfet": -1,
        **{"xi." + name: sign for name, sign in inverter.items()},
    }
    groups = {"logic": {}, "relay": {}, "timing": {}}
    for line in d["deck"].splitlines():
        if not line.startswith("X"):
            continue
        parts = line.lower().split()
        inst = parts[0]
        if inst.startswith("xg"):
            cell = parts[-1]
            scope = "relay" if cell == "sbuf" else "logic"
            fets = cells[cell]
        elif inst.startswith(("xb0_", "xp0_")):
            scope = "timing"
            fets = {"inv": inverter, "surf_tap": tap}[parts[-2]]
        elif inst.startswith(("xtx", "xrx")):
            continue
        else:
            raise ValueError(line)
        for name, sign in fets.items():
            groups[scope][f"@m.{inst}.{name}[delvto]"] = sign
    return groups


def design(case, period=480, wn=0.95):
    d = nominal(period, wn)
    data_mv, clock_mv = CASES[case]
    devices = transistors(d)
    shifts = {
        pin: sign * magnitude / 1000
        for group, table in devices.items()
        for pin, sign in table.items()
        if (magnitude := clock_mv if group == "timing" else data_mv)
    }
    if shifts:
        d["deck"] = alter(d["deck"], shifts)
    return d, shifts


def simulate(case, dest, period=480, wn=0.95, saved=False):
    d, shifts = design(case, period, wn)
    connected.simulate(d, PROFILE, dest, saved=saved)
    verify(shifts, (dest / "run.log").read_text())
    return d
