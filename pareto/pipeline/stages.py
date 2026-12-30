#!/usr/bin/env python3
"""Check each routed register bank against the mapped cut and record its constraints."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from build import DRIVES, FF, KERNEL, TOP, TRIALS, check_ages, digest, dump, replicate


def read(path):
    return json.loads(path.read_text())


def check_graph(original, actual, drive):
    """Remove only the inserted DFFs and require every original cell and connection."""
    if original["ports"] != actual["ports"]:
        raise ValueError("tile ports changed")
    old, cells = original["cells"], actual["cells"]
    bypass = {}
    for name in cells.keys() - old.keys():
        gate = cells[name]
        if gate["type"] != FF or not re.fullmatch(r"m(?:[1-9]\d*|id)_\d+", name):
            raise ValueError(f"unexpected gate {name}")
        pins = gate["connections"]
        bypass[pins["Q"][0]] = pins["D"][0]
    inputs = set(original["ports"]["rows"]["bits"] + original["ports"]["cols"]["bits"])
    for name, gate in old.items():
        expected = gate["type"]
        pins = gate["connections"]
        if expected == FF and pins["D"][0] in inputs:
            expected = DRIVES[drive]
        other = cells[name]
        if expected != other["type"] or pins.keys() != other["connections"].keys():
            raise ValueError(f"cell changed at {name}")
        for pin, (bit,) in other["connections"].items():
            visited = set()
            while bit in bypass:
                if bit in visited:
                    raise ValueError("loop in midpoint chain")
                visited.add(bit)
                bit = bypass[bit]
            if [bit] != pins[pin]:
                raise ValueError(f"changed operand at {name}/{pin}")


def bounds(data, widths, uncertainty):
    """Group rise and fall checks at every non-launch D pin by capture stage."""
    stages = [dict(setup_floor_ps=0, hold_slack_ps=None) for _ in widths[1:]]
    seen = set()
    counts = Counter()
    for p in data["endpoints"]:
        node = p["name"]
        match = re.fullmatch(r"(?:m([1-9]\d*|id)_\d+|d[01][01]_\d+_)/D:(rise|fall)", node)
        if not match or node in seen:
            raise ValueError(f"unrecognized or repeated pin {node}")
        seen.add(node)
        index = 1 if match[1] == "id" else int(match[1] or len(stages))
        if match[1] and index >= len(stages):
            raise ValueError(f"unexpected midpoint {node}")
        counts[index] += 1
        row = stages[index - 1]
        floor = p["late_ps"] + p["setup_ps"] + uncertainty
        hold = p["early_ps"] - p["hold_ps"] - uncertainty
        if floor > row["setup_floor_ps"]:
            row.update(setup_floor_ps=floor, setup_limit=node)
        if row["hold_slack_ps"] is None or hold < row["hold_slack_ps"]:
            row.update(hold_slack_ps=hold, hold_limit=node)
    if set(Counter(pin.split(":")[0] for pin in seen).values()) != {2}:
        raise ValueError("missing rise or fall edge")
    if counts != Counter({i: 2 * width for i, width in enumerate(widths) if i}):
        raise ValueError("missing or extra timing endpoints")
    return stages


def collect(name, template):
    trial = TRIALS / name
    mapped = trial / TOP
    route = trial / "route" / TOP
    data = read(route / "trial.json")
    files = [mapped / f for f in ("tile_map.json", "mapped.json", "mapped.v", "stats.json")]
    files += [route / f for f in ("timing.json", "equivalence.json")]
    for path in files:
        if digest(path) != data["sha256"][path.name]:
            raise ValueError(f"changed input {path}")
    mapping = read(mapped / "tile_map.json")
    proof = mapping["rtl_equivalence"]
    # The original cut predates the depth field and stores its SAT result
    # in the map manifest. Its midpoint width is given per dot.
    if name == "compact_cut15":
        depth = 2
        widths = [64, 4 * mapping["width_per_dot"], 40]
    else:
        depth = mapping["pipeline_cycles"]
        widths = mapping["stage_widths"]
        if (data["pipeline_cycles"] != depth or proof["proof_sha256"] != digest(mapped / "proof.ys")
                or "SAT proof finished - no model found: SUCCESS!" not in (mapped / "proof.log").read_text()):
            raise ValueError(f"missing SAT evidence at {name}")
    routed = read(route / "equivalence.json")
    if (not proof["equivalent"] or proof["capture_edge"] != depth + 1
            or len(widths) != depth + 1 or not routed["equivalent"]
            or proof["registers"] != sum(widths) or data["clock_sinks"] != sum(widths)
            or proof["mapped_sha256"] != digest(mapped / "mapped.v")
            or routed["base_sha256"] != proof["mapped_sha256"]
            or routed["edited_sha256"] != data["sha256"]["routed.v"]
            or mapping["kernel_sha256"]["mapped.json"] != digest(template / "mapped.json")):
        raise ValueError(f"inconsistent map or proof at {name}")
    tile = read(mapped / "mapped.json")["modules"][TOP]
    original = replicate(read(template / "mapped.json")["modules"][KERNEL])
    drive = mapping.get("launch_drive", 1)
    check_ages(tile, widths)
    check_graph(original, tile, drive)

    timing = read(route / "timing.json")
    corners = {}
    for corner in timing["corners"]:
        stages = bounds(corner, widths, timing["uncertainty_ps"])
        window = data["windows"][corner["name"]]
        if (max(s["setup_floor_ps"] for s in stages) != window["data_floor_ps"]
                or (min(s["hold_slack_ps"] for s in stages) >= 0) != window["feasible"]
                or max(window["data_floor_ps"], window["pulse_floor_ps"]) != window["min_period_ps"]):
            raise ValueError("stage constraints disagree with routing screen")
        corners[corner["name"]] = dict(stages=stages, pulse_floor_ps=window["pulse_floor_ps"],
                                       min_period_ps=window["min_period_ps"], feasible=window["feasible"])
    return dict(cycles=depth, launch_drive=drive, extra_ps=mapping.get("extra_ps", 0),
                stage_widths=widths, estimated_stage_ps=mapping.get("estimated_stage_ps"),
                mapped_area_um2=data["mapped_area_um2"], proof=proof,
                kernel_sha256=mapping["kernel_sha256"], tile_map_sha256=digest(mapped / "tile_map.json"),
                timing_sha256=digest(route / "timing.json"), uncertainty_ps=timing["uncertainty_ps"],
                corners=corners)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("trials", nargs="+")
    cli.add_argument("--template", type=Path, default=TRIALS / "compact1" / KERNEL)
    cli.add_argument("--out", type=Path, default=TRIALS.parent / "pareto/stages.json")
    args = cli.parse_args()
    results = {name: collect(name, args.template) for name in args.trials}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    dump(args.out, results)
    for name, report in results.items():
        print(name, "stage widths", report["stage_widths"])
        for corner, data in report["corners"].items():
            print(corner, [stage["setup_floor_ps"] for stage in data["stages"]],
                  "pulse", data["pulse_floor_ps"], "minimum", data["min_period_ps"], "ps")
