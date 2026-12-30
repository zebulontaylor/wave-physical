"""Stage one coupled transient for the shared inputs and clocks of the 2×2 tile."""

import json
from math import isclose
from pathlib import Path

from surfing.tile import run
from surfing.wires.report import digest

from . import spice, tile_check, tile_map, tile_vectors


TILE_LOCK = run.BUILD.parent / "tile_spice.lock"


def validate_route(variant):
    """Bind the tile's packed ports and physical banks to the routed mapping."""
    route = variant / "route"
    summary = json.loads((route / "summary.json").read_text())
    if summary["routed"] is not True or summary["drc"] or summary["antennas"]:
        raise ValueError("expected a clean tile route")
    for path in (variant / "mapped.v", route / "mapped.v"):
        if digest(path) != summary["sha256"]["mapped.v"]:
            raise ValueError("stale tile netlist")
    design = json.loads((route / "design.json").read_text())
    banks = design["banks"]
    if (design["inputs"] != tile_map.INPUTS or design["outputs"] != tile_map.OUTPUTS
            or design["phases"] != [f"phase{i}" for i in range(len(banks))]
            or design["evaluates"] != [f"eval{i}" for i in range(len(banks))]):
        raise ValueError("invalid tile port order")
    counts = [bank["relays"] for bank in banks]
    if (not counts or counts[-1] != len(tile_map.OUTPUTS)
            or any(type(count) is not int or count <= 0 or count % 4 for count in counts)
            or sum(counts) != summary["cell_counts"]["pulse_relay"]):
        raise ValueError("invalid tile banks")
    for cell in design["cells"]:
        if cell["type"] == "pulse_relay":
            stage = cell["stage"]
            if type(stage) is not int or not 0 <= stage < len(counts):
                raise ValueError("invalid tile relay stage")
            counts[stage] -= 1
    if any(counts):
        raise ValueError("tile bank counts differ from the mapped relays")
    return summary


def validate_deck(meta, summary):
    """Check relay coverage and the independent arithmetic before simulation."""
    tile_check.inventory(meta)
    if sum(len(stage["pulses"]) for stage in meta["stages"]) != summary["cell_counts"]["pulse_relay"]:
        raise ValueError("tile deck relay count differs from the route")
    for i, word in enumerate(meta["words"]):
        packed = sum(meta["outputs"][pin][i] << bit for bit, pin in enumerate(tile_map.OUTPUTS))
        if packed != tile_vectors.tile(word):
            raise ValueError(f"mapped tile disagrees with the reference at launch {i}")
    coupling = meta["interconnect"]["coupling_ff"]
    # The route rounds each net to six decimal places before summing.
    if coupling <= 0 or not isclose(coupling, summary["coupling_ff"], abs_tol=1e-3):
        raise ValueError("tile coupling differs from the routed network")


def prepare(variant, schedule, dest, words, corner="tt", step_ps=5):
    """Drive rows | cols << 32 and save every D, E, FAST, X, output and VDD current."""
    variant = Path(variant)
    words = list(words)
    if not words or any(type(word) is not int or not 0 <= word < 1 << 64 for word in words):
        raise ValueError("expected unsigned 64-bit tile inputs")
    if not (0 < step_ps <= 5 and schedule["guard_ps"] >= 30):
        raise ValueError("use a maximum step of 5 ps and at least 30 ps of data guard")
    summary = validate_route(variant)
    meta = spice.prepare(variant, schedule, dest, words, corner, step_ps, threads=4)
    validate_deck(meta, summary)
    return meta


def simulate(dest, *, lock_path=TILE_LOCK):
    """Serialize tile transients while allowing the model cache to serve other jobs."""
    spice.simulate(dest, lock_path=Path(lock_path))
