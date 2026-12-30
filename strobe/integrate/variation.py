"""Retune an extracted joint route under bounded local delay variation."""

import argparse
import csv
from decimal import Decimal
from pathlib import Path
import re

from . import ROOT, read, screen
from .__main__ import select
from .measure import data_circuit, normalization
from calibration import autotune, ocv, programmable
from gate import launch
from gate.inertial import quiet
from replay import routed
from sensor.check import check as check_sensor
from strobe import sdf
from timing import window
from variation import bounds


def penalty(delay, ppm):
    return window.ceil_div(delay * ppm, bounds.PPM)


def pulse_path(steps, ppm):
    """Follow the two source edges and prevent cancellation at every clock stage."""
    rise = fall = minimum = 0
    inverted = False
    for pair, invert in steps:
        inverted ^= invert
        dr, df = reversed(pair) if inverted else pair
        # The next input must arrive strictly after the current output.
        high = rise + dr - fall + penalty(rise + dr + fall, ppm)
        low = fall + df - rise + penalty(fall + df + rise, ppm)
        minimum = max(minimum, high + 1, low + 1)
        rise += dr
        fall += df
    if inverted or min(rise, fall) <= 0:
        raise ValueError("inverted or missing clock path")
    return rise, fall, minimum


def clock_checks(text, row, latencies, ppm):
    """Bound both strobe outputs, selected clock arcs and register pulse widths."""
    wires, arcs = sdf.delays(text)
    # Static select wires have a single SDF triplet and no propagation delay.
    selects = re.findall(r"\(INTERCONNECT (code\[[012]\]) (wp_strobe_mux\d/S) ", text)
    if len(set(pin for _, pin in selects)) != 7:
        raise ValueError("missing strobe select wires")
    for source, pin in selects:
        wires[pin] = source, (0, 0)

    def trace(source):
        wires["probe_clk"] = source
        return pulse_path(sdf.path(wires, arcs, row["code"], "probe"), ppm)

    roots = {}
    for bank in ("launch", "capture"):
        rise, _, _ = trace(("wp_strobe_" + bank + "/X", (0, 0)))
        # SDF rounds individual arcs to fs. Allow 20 fs on a path sum.
        roots[bank] = rise + 20
    stage = (0, "")
    distortion = 0
    for pin, latency in latencies.items():
        rise, fall, minimum = trace(wires[pin])
        if abs(rise - latency) > 20:
            raise ValueError(f"{pin}: SDF and propagated clock disagree")
        stage = max(stage, (minimum, pin))
        distortion = max(distortion, penalty(rise + fall + 40, ppm))
    return roots, stage, distortion


def data_requirements(groups, ppm, skew, mismatch):
    """Only endpoint checks span the two independent strobe branches."""
    budget = dict.fromkeys(groups, -skew)
    for k in ("setup", "hold"):
        budget[k] -= mismatch
    checks = bounds.margins(groups, budget, ppm, ppm)
    need = {k: -v["slack_fs"] + (k == "directional") for k, v in checks.items()}
    return need, {k: v["node"] for k, v in checks.items()}


def constraints(work, corner, row, clocks, captures, u, ppm):
    """Apply variation to data delays before adding differential clock penalties."""
    launches = {p[:-4] for p in clocks if p[:-4] not in captures}
    floor = row["clock"]["launch_min_ps"] - 1
    internal = corner["internal"]
    text = (work / "routed.sdf").read_text()
    circuit = data_circuit(work, text, launches, captures, internal)
    edges = quiet.arrivals(work / "internal.tsv", internal)
    # Undo the shift used to store negative arrivals before clipping signed
    # library checks and deriving the data-only variation coefficients.
    with (work / "paths.tsv").open() as stream:
        shift = normalization(csv.DictReader(stream, delimiter="\t"))
    path = work / ("normalized.tsv" if shift else "paths.tsv")
    if screen.endpoints(path, {p + "/D" for p in captures}) != corner["endpoints"]:
        raise ValueError(f"{work}: endpoint timing changed")
    pins = [dict(p, early_ps=p["early_ps"] - shift, late_ps=p["late_ps"] - shift,
                 setup_ps=p["setup_ps"] + shift, hold_ps=p["hold_ps"] - shift)
            for p in corner["endpoints"]]
    sampled = programmable.sampled_corner(dict(corner, endpoints=pins), u)
    groups = bounds.endpoint_rows(work / "paths.tsv", sampled, floor, clocks, u)
    groups["internal"] = [
        bounds.constraint(p["name"], 1000 * (p["early_ps"] - p["late_ps"] - p["guard_ps"] - u),
                          1000 * (p["early_ps"] - floor), 1000 * (p["late_ps"] - floor))
        for p in internal]
    groups["directional"] = bounds.branch_rows(circuit, internal, edges, floor, u)
    latencies = {pin: round(value * 1000) for pin, value in clocks.items()}
    roots, stage, distortion = clock_checks(text, row, latencies, ppm)
    skew = 1000 * ocv.SKEW_PS
    mismatch = penalty(sum(roots.values()), ppm)
    need, nodes = data_requirements(groups, ppm, skew, mismatch)

    # A half-cycle drive relative to one launch leaf shares the launch root.
    wires = launch.requirements((work / "raw.sdf").read_text(), launches)
    reference = row["drive_reference"].removesuffix("/CLK")
    arrival = {pin: latencies[pin + "/CLK"] for pin in launches}
    if arrival[reference] != row["drive_clock_fs"]:
        raise ValueError(f"{work}: launch reference changed")
    aperture = launch.margins(wires, arrival, reference, 100, u, 0, 0)
    longest = max(w["wire", e] for w in wires.values() for e in launch.EDGES)
    for kind, worst in aperture["worst"].items():
        key = "launch_" + kind
        nominal = 50000 - worst[kind + "_slack_fs"] + 1
        if nominal != row["needs_fs"][key]:
            raise ValueError(f"{work}: launch timing changed")
        need[key] = nominal + skew + penalty(longest, ppm)
        nodes[key] = worst["pin"] + ":" + worst["edge"]

    pulse = screen.check_pulses(work / "pulse.rpt", set(clocks), u)
    if pulse != row["pulse"]:
        raise ValueError(f"{work}: clock pulse timing changed")
    need.update(strobe=stage[0], pulse=1000 * pulse["min_period_ps"] + 2 * distortion)
    nodes.update(strobe=stage[1], pulse=pulse["limiting_pin"] + ":" + pulse["polarity"])
    nominal = bounds.margins(groups, dict.fromkeys(groups, 0))
    for k, check in nominal.items():
        if shift and k in ("setup", "hold"):
            continue
        if -check["slack_fs"] + (k == "directional") != row["needs_fs"][k]:
            raise ValueError(f"{work}: {k} differs from nominal extraction")
    return dict(row, needs_fs=need, nodes=nodes, phase_error_ps=window.ceil_div(skew + mismatch, 1000),
                strobe_rise_fs=roots, pulse_distortion_fs=distortion,
                checks={k: len(group) for k, group in groups.items()})


def extract(folder, name, row, table):
    work = folder / name / str(row["code"])
    for filename, key in (("timing.json", "timing"), ("clock.tsv", "clock"), ("pulse.rpt", "pulse"),
                          ("routed.sdf", "sdf"), ("raw.sdf", "raw_sdf"), ("paths.tsv", "paths"),
                          ("internal.tsv", "internal")):
        digest = screen.digest(work / filename)
        field = key + "_sha256"
        # Older nominal tables only bind the rounded timing and worst branch.
        if key in ("internal", "paths"):
            row.setdefault(field, digest)
        if row[field] != digest:
            raise ValueError(f"{work}: changed {filename}")
    timing = read(work / "timing.json")
    window.validate(timing)
    corner, = timing["corners"]
    u = table["uncertainty_ps"]
    if corner["name"] != name or timing["uncertainty_ps"] != u or not corner["internal"]:
        raise ValueError(f"{work}: inconsistent timing")
    captures = {p["name"].split("/")[0] for p in corner["endpoints"]}
    endpoints = {p + "/D" for p in captures}
    clocks = {}
    with (work / "clock.tsv").open() as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if r["rise_min_ns"] != r["rise_max_ns"] or r["pin"] in clocks:
                raise ValueError(f"{work}: inconsistent clock timing")
            clocks[r["pin"]] = Decimal(r["rise_min_ns"]) * 1000
    if (len(clocks) != row["annotation"]["flops"]
            or screen.clock_ranges(work / "clock.tsv", set(clocks), endpoints) != row["clock"]):
        raise ValueError(f"{work}: changed clock inventory or arrival range")
    return constraints(work, corner, row, clocks, captures, u, table["ocv_ppm"])


def generate(path, *, ocv_ppm=50000, margin_ps=25, step_ps=10):
    """Return a new integrated program without altering the nominal extraction."""
    path = Path(path)
    table = read(path)
    window.integer(ocv_ppm, "ocv_ppm", 1)
    window.integer(margin_ps, "margin_ps", 0)
    window.integer(step_ps, "step_ps", 2)
    if ocv_ppm >= bounds.PPM or step_ps % 2 or step_ps > 25600:
        raise ValueError("need variation below 1e6 ppm and even period step in 2..25600 ps")
    for k in ("jitter_ps", "drift_ppm", "uncertainty_ps", "step_ps"):
        window.integer(table[k], k, 0)
    if (table["capture_cycles"] not in (2, 3) or table["drift_ppm"] >= bounds.PPM
            or not 2 <= table["step_ps"] <= 25600 or table["step_ps"] % 2):
        raise ValueError("invalid nominal clock settings")
    if (table["integrated"] is not True or not table.get("sample_at_edge") or table["ocv_ppm"]
            or table["route"] != dict(routed=1, drc=0, antenna=0)
            or set(table["scenarios"]) != set(autotune.CORNERS)):
        raise ValueError("expected a nominal integrated route with edge sampling and TT, FF, SS")
    folder = path.parent / "route" / table["top"]
    sensor_path = ROOT / "sensor/results.json"
    hashes = table["sha256"]
    for filename in ("routed.v", "routed.spef", "cells.v"):
        if screen.digest(folder / filename) != hashes[filename]:
            raise ValueError(f"changed {filename}")
    if (screen.digest(sensor_path) != hashes["sensor.json"]
            or screen.digest(routed.LIB) != hashes[routed.LIB.name]):
        raise ValueError("sensor or Liberty inputs changed")
    sensor = read(sensor_path)
    check_sensor(sensor)
    libraries = [screen.PREFIX + corner + ".lib" for corner in screen.CORNERS]
    if (sensor["uncertainty_ps"] != table["uncertainty_ps"]
            or any(hashes[lib] != sensor["sha256"][lib] for lib in libraries)):
        raise ValueError("sensor and route uncertainties or libraries differ")
    table.update(ocv_ppm=ocv_ppm, margin_ps=margin_ps, original_step_ps=table["step_ps"],
                 step_ps=step_ps, skew_ps=ocv.SKEW_PS, nominal_sha256=screen.digest(path))
    scenarios = {}
    for tag, name in autotune.CORNERS.items():
        scenario = table["scenarios"][tag]
        if scenario["corner"] != name or [r["code"] for r in scenario["codes"]] != list(range(8)):
            raise ValueError(f"{tag}: need all eight nominal codes")
        rows = [extract(folder, name, row, table) for row in scenario["codes"]]
        scenarios[tag] = select(name, rows, table)
    table["scenarios"] = scenarios
    table["original_feasible"] = all(r["original_check"] and r["original_check"]["passed"]
                                     for r in scenarios.values())
    return programmable.program(table, sensor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--ocv-ppm", type=int, default=50000)
    parser.add_argument("--margin-ps", type=int, default=25)
    parser.add_argument("--step-ps", type=int, default=10)
    args = parser.parse_args()
    try:
        result = generate(**vars(args))
        out = args.path.with_name("integrated_ocv.json")
        screen.dump(out, result)
        print(out)
        return 0 if result["feasible"] else 1
    except (ValueError, KeyError, OSError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
