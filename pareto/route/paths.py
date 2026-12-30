#!/usr/bin/env python3
"""Decompose the limiting physical setup and hold paths on a routed tile."""

import argparse
from collections import defaultdict
from decimal import Decimal
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from screen import CORNERS, PREFIX, check_annotation, digest, dump, run
from trial import fingerprints, read, verify_hashes, windows


def critical(text, check):
    """Read full_clock_expanded with input pins included to expose every wire."""
    mode = "max" if check == "setup" else "min"
    path, = [p for p in text.split("Startpoint: ")[1:] if f"Path Type: {mode}\n" in p]
    start, end = re.match(r"(\S+) .*\nEndpoint: (\S+) ", path).groups()
    field = r"([-\d.]+)\s+"
    pattern = "^ +" + field * 2 + r"([\^v]) (\S+) \((\S+)\)$"
    pins = [(Decimal(delay) * 1000, Decimal(arrival) * 1000, edge, name, kind)
            for delay, arrival, edge, name, kind in re.findall(pattern, path, re.MULTILINE)]
    names = [p[3] for p in pins]
    launch, capture = names.index(start + "/CLK"), len(names) - 1
    if pins[capture][3] != end + "/CLK" or pins[launch + 1][3] != start + "/Q":
        raise ValueError("unexpected sequential path")
    end_d = names.index(end + "/D")
    work = pins[launch + 2:end_d + 1]
    # Input pins carry the wire increment. The output pin of the same gate
    # carries its cell increment. The last input pin is the receiving D.
    if (len(work) % 2 != 1 or any(a[3].rsplit("/", 1)[0] != b[3].rsplit("/", 1)[0]
                                  for a, b in zip(work[::2], work[1::2]))):
        raise ValueError("expected alternating wire and cell increments")
    wire = sum(p[0] for p in work[::2])
    logic = sum((p[0] for p in work[1::2]), Decimal(0))
    cq = pins[launch + 1][0]
    launch_clock = pins[launch][1]
    capture_clock = pins[capture][1] - (10000 if mode == "max" else 0)
    crpr = Decimal(re.search("^ +" + field * 2 + "clock reconvergence pessimism", path, re.M)[1]) * 1000
    library = Decimal(re.search("^ +" + field * 2 + "library " + check + " time", path, re.M)[1]) * 1000
    slack = Decimal(re.search("^ +" + field + r"slack \(", path, re.M)[1]) * 1000
    budget = cq + wire + logic + launch_clock - capture_clock - crpr - library
    if abs(budget - (10000 - slack if mode == "max" else slack)) > Decimal("0.05"):
        raise ValueError(f"{check} path does not reconstruct OpenSTA slack")
    return dict(launch=start, capture=end, edge="rise" if work[-1][2] == "^" else "fall",
                launch_clock_ps=float(launch_clock), capture_clock_ps=float(capture_clock),
                launch_minus_capture_ps=float(launch_clock - capture_clock),
                clock_to_q_ps=float(cq), logic_ps=float(logic), wire_ps=float(wire),
                logic_cells=[p[4].removeprefix(PREFIX) for p in work[1::2]],
                crpr_ps=float(crpr), bound_ps=float(budget),
                **{check + "_ps": float(-library if mode == "max" else library)})


def aperture(endpoints):
    by_pin = defaultdict(dict)
    for row in endpoints:
        pin, edge = row["name"].rsplit(":", 1)
        if edge in by_pin[pin]:
            raise ValueError("duplicate endpoint")
        by_pin[pin][edge] = row
    if any(group.keys() != {"rise", "fall"} for group in by_pin.values()):
        raise ValueError("missing endpoint edge")
    def worst(rows, key):
        return max(p[key] for p in rows)
    aperture, pin = max((worst(rows.values(), "setup_ps") + worst(rows.values(), "hold_ps"), pin)
                        for pin, rows in by_pin.items())
    return dict(max_setup_ps=worst(endpoints, "setup_ps"), max_hold_ps=worst(endpoints, "hold_ps"),
                max_same_pin_aperture_ps=aperture, aperture_pin=pin)


def layout(report, data, depth, wave):
    """Keep global placement density separate from placed area before fillers."""
    route = report.parent
    mapping = route.parents[1] / route.name / "tile_map.json"
    log = route / "openroad.log"
    verify_hashes([mapping, log], data["sha256"])
    tile = read(mapping)
    widths = [64, 40] if wave else tile.get("stage_widths", [64, data["bits"][2], 40])
    if sum(widths) != data["clock_sinks"] or not wave and len(widths) != depth + 1:
        raise ValueError("register bank counts disagree")
    text = log.read_text()
    minimum = max(map(float, re.findall(r"Minimum Feasible Density\s+([\d.]+)", text)))
    targets = list(map(float, re.findall(r"Placement target density:\s+([\d.]+)", text)))
    adjusted = list(map(float, re.findall(r"adjusting to uniform density ([0-9]+\.[0-9]+)", text)))
    rows, = {float(v) for v in re.findall(r"Core area:\s+([\d.]+) um\^2", text)}
    return dict(stage_widths=widths, row_area_um2=rows, placement_min_density=minimum,
                placement_target_density=targets[0], placement_final_density=targets[-1],
                adjusted_density=adjusted, tile_map_sha256=digest(mapping))


def breakdown(trial):
    base = ROOT / "build/trials" / trial
    report, = base.glob("route/tiledcompact_*/trial.json")
    route = report.parent
    data = read(report)
    timing = read(route / "timing.json")
    summary = read(route / "summary.json")
    pdk = Path(os.environ["SKY130HD"]).resolve()
    libs = [pdk / (PREFIX + corner + ".lib") for corner in CORNERS]
    inputs = [route / f for f in ("routed.v", "routed.spef", "timing.json", "summary.json")]
    verify_hashes([*inputs, *libs], data["sha256"])
    wave = data["top"].endswith("_wave")
    depth = data.get("wave_cycles" if wave else "pipeline_cycles", 2)
    if (timing["uncertainty_ps"] != 20 or data["core_um"] != 260
            or windows(timing, summary, depth if wave else 1) != data["windows"]):
        raise ValueError("trial constraints or windows changed")
    corners = {}
    for corner, lib, bounds in zip(CORNERS, libs, timing["corners"], strict=True):
        if bounds["name"] != corner:
            raise ValueError("unexpected corner order")
        work = ROOT / "build/pareto/route" / trial / corner
        work.mkdir(parents=True, exist_ok=True)
        run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "measure.tcl")],
            work, "sta.log", TOP=data["top"], LIB=str(lib), NETLIST=str(route / "routed.v"),
            PARASITICS=str(route / "routed.spef"))
        if "Warning:" in (work / "sta.log").read_text():
            raise ValueError(f"inspect {work / 'sta.log'}")
        check_annotation(work / "parasitics.rpt")
        text = (work / "critical.rpt").read_text()
        row = aperture(bounds["endpoints"])
        constraints = data["windows"][corner]
        pulse = constraints["pulse_floor_ps"]
        row.update(setup=critical(text, "setup"), hold=critical(text, "hold"),
                   pulse_floor_ps=pulse, ideal_floor_ps=max(row["max_same_pin_aperture_ps"] + 40, pulse),
                   window=constraints)
        setup = max(p["late_ps"] + p["setup_ps"] for p in bounds["endpoints"])
        hold = min(p["early_ps"] - p["hold_ps"] for p in bounds["endpoints"])
        if (abs(row["setup"]["bound_ps"] - setup) > 2.05
                or abs(row["hold"]["bound_ps"] - hold) > 2.05):
            raise ValueError("limiting path disagrees with rounded endpoint bounds")
        corners[corner] = row
    keys = ["top", "bits", "clock_sinks", "area_um2", "core_um", "mapped_area_um2",
            "mapped_sequential_um2", "clock_buffers", "delay_area_um2", "launch_clock_stages", "tools"]
    result = {k: data[k] for k in keys}
    result.update(layout(report, data, depth, wave))
    result.update(trial=trial, cycles=depth, wave=wave, uncertainty_ps=20, corners=corners,
                  sha256=fingerprints([report, *inputs, *libs, HERE / "measure.tcl"]))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", nargs="+")
    args = parser.parse_args()
    for trial in args.trial:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", trial):
            parser.error("invalid trial name")
        result = breakdown(trial)
        path = ROOT / "build/pareto/route" / trial / "paths.json"
        dump(path, result)
        print(path)
