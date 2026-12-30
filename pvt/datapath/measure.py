#!/usr/bin/env python3
"""Recheck a routed two-cycle wave at each characterized cell corner."""

import argparse
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LAB = ROOT.parent / "wave-lab"
LIB = ROOT / "build/pvt/lib"
OUT = ROOT / "build/pvt/datapath"
sys.path[:0] = [str(ROOT), str(ROOT / "gate"), str(ROOT.parent / "wave-eda")]
from gate import launch, trial
from gate.inertial import quiet
from replay import routed
from screen import CORNERS, PREFIX, check_annotation, check_pulses, digest, dump, endpoints, internals, run
from calibration import aperture, autotune, divider
from timing import window
from pvt.datapath.grid import STEP, JITTER, DRIFT, grid

DESIGNS = {"tile_cm3100": LAB / "reports/calibration/tile_cm3100",
           "binary_dot": LAB / "examples/binary_dot/results",
           "tile_r3": LAB / "reports/calibration/robust/validation/tile_r3"}
# OpenROAD writes the time of extraction on line three. These hashes cover
# every other byte of the two original SPEFs, including line endings.
SPEF_WITHOUT_DATE = {
    "tile_cm3100": "9e277d36f44c175ed1e564bb9dfd92fea9514adca431f6845a6deafc7bb35bfc",
    "binary_dot": "b5ec87c6a6478f92e9ae9b15b1d30798f7b189cd4209f2fddb47e865e4288d20",
    "tile_r3": "3461be0c32e72974cb72e17b7a8f4c23dc8da6ee5e9b7bfb758aa5d6e1c3abd1",
}
UNCERTAINTY = GUARD = 20


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=window.unique_keys)


def spef_hash(design, contents):
    """Check an OpenROAD re-extraction without modifying the file passed to STA."""
    header, top, stamp, body = contents.split(b"\n", 3)
    if not re.fullmatch(rb'\*DATE "[^"\r\n]+"', stamp):
        raise ValueError("expected one quoted SPEF *DATE on line three")
    if sha256(b"\n".join((header, top, body))).hexdigest() != SPEF_WITHOUT_DATE[design]:
        raise ValueError(f"{design}: SPEF differs outside the extraction date")
    return sha256(contents).hexdigest()


def prepare(design, route):
    """Bind a local route to the archived netlist, SPEF, and register banks."""
    archive = DESIGNS[design]
    summary, info = (read(archive / name) for name in ("summary.json", "manifest.json"))
    if not summary["routed"] or info["source_sha256"] != summary["sha256"]:
        raise ValueError("gate and timing reports disagree")
    local = (route or ROOT / info["route"]).resolve()
    if digest(local / "routed.v") != summary["sha256"]["routed.v"]:
        raise ValueError(f"{local}: netlist differs from the saved route")
    actual = spef_hash(design, (local / "routed.spef").read_bytes())
    if route is None and actual != summary["sha256"]["routed.spef"]:
        raise ValueError(f"{local}: archived SPEF hash changed")
    if digest(archive / "timing.json") != summary["sha256"]["timing.json"]:
        raise ValueError("anchor timings changed")
    cells, banks = trial.checked_interface(local, info)
    if any(info[k] != banks[k] for k in ("launches", "captures", "middles")) or banks["middles"]:
        raise ValueError("wrong register banks")
    return local, cells, info


def measure(route, cells, info, lib, work):
    """Measure unmodified Liberty first. A second run tags conditional arcs for SDF."""
    corner = lib.stem.removeprefix(PREFIX)
    work.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(route / "routed.v", work / "routed.v")
    run(["sta", "-no_init", "-exit", str(ROOT / "scripts/measure.tcl")], work, "sta.log",
        TOP=info["top"], NETLIST=str(route / "routed.v"), PARASITICS=str(route / "routed.spef"),
        LIB=str(lib), INTERNAL="1", WAVE_CLOCK_PORT="clk")
    if "Warning:" in (work / "sta.log").read_text():
        raise ValueError(f"inspect OpenSTA warnings in {work / 'sta.log'}")
    check_annotation(work / "parasitics.rpt")
    # Keep the original route directory read-only. The gate exporter compares
    # the second pass against the paths from this corner under its route root.
    tag = corner[:2]
    gate = dict(info, annotation={})
    model = trial.export(work.parent, work, corner, lib, cells, gate)
    (work / "cells.v").write_text(model)
    if digest(work / "cells.v") != info["sha256"]["cells.v"]:
        raise ValueError(f"{corner} changed the digital cell model")
    (work / tag / "raw.sdf").replace(work / "raw.sdf")
    (work / f"{tag}.sdf").replace(work / "gate.sdf")
    dump(work / "annotation.json", gate["annotation"][tag])


def timing(work, info, reference):
    endpoints_set = {n + "/D" for n in info["captures"]}
    clocks = {n + "/CLK" for n in info["launches"] + info["captures"]}
    internal_set = {p["name"] for p in reference["corners"][0]["internal"]}
    corner = dict(name=work.name, endpoints=endpoints(work / "paths.tsv", endpoints_set),
                  internal=internals(work / "internal.tsv", internal_set, GUARD))
    data = dict(uncertainty_ps=UNCERTAINTY, corners=[corner])
    window.validate(data)
    dump(work / "timing.json", data)
    pulse = check_pulses(work / "pulse.rpt", clocks, UNCERTAINTY)
    return data, pulse


def characterize(work, info, reference, lib):
    data, pulse = timing(work, info, reference)
    pins = data["corners"][0]["internal"]
    edges = quiet.arrivals(work / "internal.tsv", pins)
    circuit = routed.load(work / "gate.sdf")
    worst = quiet.inspect(circuit, pins, 10000, UNCERTAINTY, edges)[0]
    directional = worst["nominal_threshold_fs"] // 1000 + UNCERTAINTY + 1
    coverage = read(work / "annotation.json")
    if (digest(work / "raw.sdf") != coverage["raw_sdf_sha256"] or
            digest(work / "gate.sdf") != coverage["sdf_sha256"]):
        raise ValueError(f"{work}: SDF changed after export")
    capture = info["captures"][0]
    clocks = launch.clock_insertions((work / "gate.sdf").read_text(), [*info["launches"], capture])
    inputs = launch.requirements((work / "raw.sdf").read_text(), info["launches"])

    def aperture(period):
        limits = launch.margins(inputs, clocks, capture, period, UNCERTAINTY, JITTER, DRIFT)
        return min(p[key + "_slack_fs"] for key, p in limits["worst"].items())

    # Subtract slack from an ideal 5 ns half-cycle to recover the launch
    # requirement. A 1 ps period similarly exposes the two-cycle bounds.
    drive = launch.margins(inputs, clocks, capture, 10000, UNCERTAINTY, 0, 0)["worst"]
    checks = window.solve(data, 2, period_ps=1)["checks"]
    row = dict(lib_sha256=digest(lib), timing_sha256=digest(work / "timing.json"),
               sdf_sha256=coverage["sdf_sha256"], raw_sdf_sha256=coverage["raw_sdf_sha256"],
               slew_or_cap_violations=bool((work / "limits.rpt").read_text().strip()),
               setup_ps=2 - checks["setup"]["slack_ps"], max_period_ps=1 + checks["hold"]["slack_ps"],
               internal_ps=1 - checks["internal"]["slack_ps"],
               pulse_min_period_ps=pulse["min_period_ps"], directional_min_period_ps=directional,
               directional_threshold_fs=worst["nominal_threshold_fs"],
               launch_setup_fs=5_000_000 - drive["setup"]["setup_slack_fs"],
               launch_hold_fs=5_000_000 - drive["hold"]["hold_slack_fs"],
               limiting={key: p["node"] for key, p in checks.items()})
    row["limiting"].update(pulse=pulse["limiting_pin"] + ":" + pulse["polarity"],
                           directional=[worst["source"], worst["sink"]],
                           **{"launch_" + k: v["pin"] + ":" + v["edge"] for k, v in drive.items()})
    row.update(grid(row))
    sweep = divider.sweep(data, 2, STEP // 2, 512, JITTER, DRIFT, pulse["min_period_ps"],
                          directional, launch_margin_fs=aperture)
    if not row["slew_or_cap_violations"]:
        best = sweep["interior"] or {}
        if ([d * STEP // 2 for d in sweep["divisors"]] != row["grid_ps"] or
                best.get("period_ps") != row["period_ps"] or
                best.get("combined_margin_fs") != max(row["margins_fs"], default=None)):
            raise ValueError(f"{work}: compact bounds disagree with divider sweep")
    return row


def header(design, route=None):
    archive = DESIGNS[design]
    info = read(archive / "manifest.json")
    summary = read(archive / "summary.json")
    hashes = {**summary["sha256"], "cells.v": info["sha256"]["cells.v"]}
    if route:
        actual = spef_hash(design, (route / "routed.spef").read_bytes())
        if actual != hashes["routed.spef"]:
            hashes["archived.spef"] = hashes["routed.spef"]
            hashes["routed.spef"] = actual
    return dict(design=design, top=info["top"], step_ps=STEP, jitter_ps=JITTER, drift_ppm=DRIFT,
                uncertainty_ps=UNCERTAINTY, guard_ps=GUARD, cycles=2, phase_ps=0,
                launch_bits=len(info["launches"]), capture_bits=len(info["captures"]),
                internal_pins=summary["internal_pins"], pulse_checks=2 * summary["flops"],
                sha256=hashes, corners={})


@cache
def nominal_anchors(design):
    archive = DESIGNS[design]
    if design != "tile_r3":
        return read(archive / "table.json")["scenarios"]
    # tile_r3's gate table chooses the fastest code after ±5% derates.
    # Reconstruct the nominal interior choices from its full pin data.
    timing, pulses, branches, hashes = autotune.reports(
        archive / "timing.json", archive / "summary.json",
        archive / "directional.json", archive / "manifest.json")
    drives = aperture.bind(read(archive / "launch_inputs.json"), read(archive / "manifest.json"),
                           UNCERTAINTY, hashes)
    return autotune.characterize(timing, pulses, branches, launch=drives)


def check_launch(archive, tag, row):
    """Match both input slacks at the validation run's variation-aware preset."""
    validation = read(archive / "validation.json")["corners"][tag]
    point = read(archive / "ocv/table.json")["scenarios"][tag]["point"]
    pins = read(archive / "launch_inputs.json")[tag]["pins_fs"]
    longest = max(max(pin["wire"]) for pin in pins.values())
    extra = 20_000 + window.ceil_div(longest * 50_000, 1_000_000)
    period = point["period_ps"]
    half = period // 2
    after = 1000 * (half - divider.error(half, JITTER, DRIFT)) - extra
    before = after - 1000 * divider.error(period, JITTER, DRIFT)
    expected = validation["launch"]
    if (period != validation["selected_ps"] or period not in validation["legal_ps"]
            or not set(validation["legal_ps"]).issubset(row["grid_ps"])
            or expected["extra_fs"] != extra
            or any(expected[k + "_pin"] != row["limiting"]["launch_" + k].split(":")[0]
                   for k in ("setup", "hold"))
            or expected["setup_fs"] != before - row["launch_setup_fs"]
            or expected["hold_fs"] != after - row["launch_hold_fs"]):
        raise ValueError(f"{archive.name}/{tag}: launch slacks differ from validation")


def check_anchor(design, name, row):
    """The upstream and project libraries must reproduce the archived three-corner results."""
    archive, tag = DESIGNS[design], name[:2]
    anchor = nominal_anchors(design)[tag]
    if design == "tile_r3":
        check_launch(archive, tag, row)
    coverage = read(archive / "manifest.json")["annotation"][tag]
    branch = read(archive / "directional.json")[tag]
    data = read(archive / "timing.json")
    data["corners"] = [c for c in data["corners"] if c["name"] == name]
    checks = window.solve(data, 2, period_ps=1)["checks"]
    timing_hash = sha256((json.dumps(data, indent=2) + "\n").encode()).hexdigest()
    if (row["timing_sha256"] != timing_hash or row["sdf_sha256"] != coverage["sdf_sha256"]
            or row["raw_sdf_sha256"] != coverage["raw_sdf_sha256"]
            or row["directional_threshold_fs"] != branch["threshold_fs"]
            or row["limiting"]["directional"] != [branch["source"], branch["sink"]]
            or row["setup_ps"] != 2 - checks["setup"]["slack_ps"]
            or row["internal_ps"] != 1 - checks["internal"]["slack_ps"]
            or any(row["limiting"][k] != v["node"] for k, v in checks.items())
            or any(row[k] != anchor[k] for k in ("min_period_ps", "max_period_ps",
                                                "directional_min_period_ps", "pulse_min_period_ps"))
            or row["period_ps"] != anchor["point"]["period_ps"]
            or len(row["grid_ps"]) != anchor["candidates"]):
        raise ValueError(f"{design}/{name}: anchor differs from the archived gate or timing report")


def verify(design, output, route=None):
    """Check saved hashes against their sources and replay the clock sweep without STA."""
    libs = read(HERE.parent / "lib/manifest.json")["corners"]
    if dict(output, corners={}) != header(design, route) or output["corners"].keys() != libs.keys():
        raise ValueError(f"{design}: inconsistent coverage or clock parameters")
    for name, row in output["corners"].items():
        lib = libs[name]
        if (row["lib_sha256"] != lib["sha256"] or row["in_range"] is not lib["in_range"]
                or row["slew_or_cap_violations"] is not False
                or not all(re.fullmatch("[0-9a-f]{64}", row[k])
                           for k in ("timing_sha256", "sdf_sha256", "raw_sdf_sha256"))):
            raise ValueError(f"{design}/{name}: check input hashes and electrical limits")
        if row["directional_min_period_ps"] != row["directional_threshold_fs"] // 1000 + UNCERTAINTY + 1:
            raise ValueError(f"{design}/{name}: invalid directional floor")
        if any(row[key] != value for key, value in grid(row).items()):
            raise ValueError(f"{design}/{name}: incorrect guarded periods")
        if name in CORNERS:
            if lib["control_sha256"] != output["sha256"][lib["file"]]:
                raise ValueError(f"{design}/{name}: wrong control library")
            check_anchor(design, name, row)


def build(design, route):
    route, cells, info = prepare(design, route)
    reference = read(DESIGNS[design] / "timing.json")
    output = header(design, route)
    libs = read(HERE.parent / "lib/manifest.json")["corners"]
    folder = OUT / design
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("routed.v", "routed.spef"):
        shutil.copyfile(route / name, folder / name)
    # Expose full-resolution SDF and timing to the gate bench. Use a separate
    # directory for the project's original three OpenROAD libraries.
    for name in sorted(libs, key=lambda c: (c not in CORNERS, c)):
        entry = libs[name]
        lib = LIB / entry["file"]
        if digest(lib) != entry["sha256"]:
            raise ValueError(f"unexpected library {lib}")
        work = folder / name
        if name in CORNERS:
            control = routed.SKY130HD.resolve() / lib.name
            if digest(control) != entry["control_sha256"]:
                raise ValueError(f"wrong OpenROAD library {control}")
            original = folder / "controls" / name
            original.parent.mkdir(exist_ok=True)
            for filename in ("routed.v", "routed.spef"):
                shutil.copyfile(route / filename, original.parent / filename)
            measure(route, cells, info, control, original)
            check_anchor(design, name, characterize(original, info, reference, control))
        measure(route, cells, info, lib, work)
        row = characterize(work, info, reference, lib)
        row["in_range"] = entry["in_range"]
        if name in CORNERS:
            check_anchor(design, name, row)
        output["corners"][name] = row
        print(f"{name} {row['min_period_ps']}..{row['max_period_ps']} ps, preset {row['period_ps']}")
    verify(design, output, route)
    path = OUT / f"{design}.json"
    dump(path, output)
    print(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the saved reports offline")
    parser.add_argument("--design", choices=DESIGNS, help="default: all designs")
    parser.add_argument("--route", type=Path, help="local route directory for a single design")
    args = parser.parse_args()
    if args.route and (args.check or not args.design):
        parser.error("--route requires one design and a new measurement")
    try:
        for design in [args.design] if args.design else DESIGNS:
            if args.check:
                output = read(HERE / f"{design}.json")
                verify(design, output)
                print(f"Verified {design} grids for {len(output['corners'])} characterized points")
            else:
                build(design, args.route)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
