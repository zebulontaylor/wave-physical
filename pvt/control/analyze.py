#!/usr/bin/env python3
"""Check the routed reference domain and both directions of its monitor interface."""

import argparse
import csv
import json
import math
from pathlib import Path
import re

from connect import LINK_C_PF, LINK_R_OHM, connect
from route import CORE, HERE, OUT, ROOT, TOP, sources
from clock import report
from screen import check_annotation, check_pulses, digest, dump, run
from sensor.check import HALF_ERROR_PS, PERIOD_ERROR_PS, REFERENCE_PS, UNCERTAINTY_PS

MANIFEST = HERE.parent / "lib/manifest.json"
LIB = OUT.parent / "lib"
SENSOR = "pvt_sensor_wave"
PROBE = "sensor/launch/D"
TAPS = [f"sensor/sample{i}/D" for i in range(4)]
SHORT = REFERENCE_PS - PERIOD_ERROR_PS
LONG = REFERENCE_PS + PERIOD_ERROR_PS
STRESS = (0, 1, 5)


def read(path):
    return json.loads(path.read_bytes())


def inventory(mod, sensor):
    clocks, groups = report.inventory(mod, "wave_clock")
    samples = set.union(*(groups.pop(f"taps[{i}]") for i in range(4)))
    groups["out"].remove("probe")
    clocks = {"control/" + pin for pin in clocks}
    for group in groups.keys() - {"out"}:
        groups[group] = {"control/" + pin for pin in groups[group]}
    samples = {"control/" + pin for pin in samples}
    launch = {PROBE}
    clocks |= {pin[:-1] + "CLK" for pin in launch | set(TAPS)}
    if (len(samples) != 4 or groups["reg"] & samples
            or sensor["registers"] != 5 or sensor["output_bits"] != 4):
        raise ValueError("unexpected sensor boundary")
    parts = dict(controller=groups["reg"], probe=launch, taps=samples)
    groups["reg"] = groups["reg"] | launch | samples | set(TAPS)
    return clocks, groups, parts


def first_captures(slacks):
    """Use both transitions to bound the old and new level at each sampled tap."""
    indices, margins = [], []
    for tap in TAPS:
        # The reference report checks setup at the next edge and hold at
        # this edge. Shift both checks to the first unambiguous capture.
        late = REFERENCE_PS - slacks[tap, "max"] + UNCERTAINTY_PS
        early = slacks[tap, "min"] - UNCERTAINTY_PS
        k = math.ceil(late / SHORT)
        margin = min(k * SHORT - late, early - (k - 1) * LONG)
        indices.append(k)
        margins.append(margin)
    return dict(indices=indices, margin_ps=min(margins),
                resolved=min(margins) >= 0 and 1 <= min(indices) and max(indices) <= 10)


def slack_summary(path, groups, parts):
    # Validate all four checks per register and every synchronous port.
    summary = report.summarize(path, groups)
    slacks = {}
    with path.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if row["group"] == "reg":
                key = row["pin"], row["sense"]
                slacks[key] = min(slacks.get(key, math.inf), math.floor(float(row["slack_ps"])))

    def worst(pins, sense):
        return min(slacks[p, sense] for p in pins) - UNCERTAINTY_PS

    result = {name: dict(setup_ps=worst(pins, "max") - PERIOD_ERROR_PS,
                         hold_ps=worst(pins, "min")) for name, pins in parts.items()}
    out = summary["outputs"]
    code = max(out[f"clk_code[{i}]"]["late_ps"] for i in range(4))
    result.update(inputs=summary["inputs"], capture=first_captures(slacks),
                  code_lead_ps=SHORT + out["clk_req"]["early_ps"] - code - UNCERTAINTY_PS)
    return result


def electrical(work):
    """OpenSTA reports slew in ns and load in pF. Keep sub-ps and sub-fF slack."""
    values = {}
    for key in ("slew", "capacitance"):
        pin, limit, actual, slack, verdict = (work / (key + ".rpt")).read_text().strip().splitlines()[-1].split()
        if verdict not in ("(MET)", "(VIOLATED)") or abs(float(limit) - float(actual) - float(slack)) > 1e-6:
            raise ValueError(f"invalid {key} report at {work}")
        values[key] = [pin, round(float(slack) * 1000, 4)]
    values["electrical_violations"] = bool((work / "limits.rpt").read_text().strip())
    return values


def measure(pair, corner, percent, lib, clocks, groups, parts):
    work = pair / corner / str(percent)
    work.mkdir(parents=True, exist_ok=True)
    run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "timing.tcl")],
        work, "sta.log", LIB=str(lib), NETLIST=str(pair / "pair.v"),
        SPEF=str(pair / "pair.spef"), PERCENT=str(percent))
    if "Warning:" in (work / "sta.log").read_text() or (work / "period.rpt").stat().st_size:
        raise ValueError(f"check STA warnings and minimum periods in {work}")
    # Strip only the two hierarchy prefixes when checking for CTS dummy loads.
    parasitics = (work / "parasitics.rpt").read_text()
    flat = work / "annotation.rpt"
    flat.write_text(re.sub(r"(?:control|sensor)/(?=clkload)", "", parasitics))
    check_annotation(flat)
    pulse = check_pulses(work / "pulse.rpt", clocks, UNCERTAINTY_PS, derated=bool(percent))
    row = slack_summary(work / "paths.tsv", groups, parts)
    row.update(pulse_checks=pulse["checks"], pulse_floor_ps=pulse["min_period_ps"],
               **electrical(work))
    return row


def verify_route(base, top):
    folder = base / "route" / top
    log = (folder / "openroad.log").read_text()
    proof = read(folder / "equivalence.json")
    if (not proof["routed"] or not proof["equivalent"] or proof["top"] != top
            or proof["base_sha256"] != digest(base / top / "mapped.v")
            or proof["edited_sha256"] != digest(folder / "routed.v")
            or f"ROUTE top={top} routed=1 drc=0 antenna=0" not in log):
        raise ValueError(f"stale or failed route at {folder}")
    area, = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.MULTILINE)
    hashes = {p: digest(folder / p) for p in ("routed.v", "routed.spef", "route.tcl", "equivalence.json")}
    return dict(area_um2=float(area), proof=proof, sha256=hashes, openroad=log.splitlines()[0])


def analyze(base, monitor):
    inputs = read(base / "inputs.json")
    if any(inputs[p.name] != digest(p) for p in sources(base)):
        raise ValueError("changed controller RTL")
    controller, sensor = verify_route(base, TOP), verify_route(monitor, SENSOR)
    sizing = read(base / "sizing.json")
    stats = read(base / TOP / "stats.json")["design"]
    design = read(base / TOP / "mapped.json")["modules"][TOP]
    if (not sizing["equivalent"] or sizing["plan_sha256"] != digest(base / "plan.json")
            or sizing["edited_sha256"] != controller["proof"]["base_sha256"]):
        raise ValueError("sizing proof differs from routed mapping")
    controller.update(sizing=sizing, core_um=CORE, threads=4, or_seed=-1,
                      mapped_area_um2=stats["area"], sequential_um2=stats["sequential_area"])
    a = base / "route" / TOP
    b = monitor / "route" / SENSOR
    pair = base / monitor.name
    pair.mkdir(exist_ok=True)
    (pair / "pair.v").write_text("\n".join(p.read_text() for p in
                              (a / "routed.v", b / "routed.v", HERE / "pair.v")))
    (pair / "pair.spef").write_text(connect((a / "routed.spef").read_text(),
                                           (b / "routed.spef").read_text()))
    clocks, groups, parts = inventory(design, sensor["proof"])
    if len(clocks) != controller["proof"]["registers"] + sensor["proof"]["registers"]:
        raise ValueError("unexpected register inventory")
    libs = read(MANIFEST)["corners"]
    results = {c: {} for c in libs}
    for percent in STRESS:
        for name, meta in libs.items():
            lib = LIB / meta["file"]
            if digest(lib) != meta["sha256"]:
                raise ValueError(f"changed Liberty file {lib}")
            row = measure(pair, name, percent, lib, clocks, groups, parts)
            results[name][str(percent)] = row
            print(name, percent, row["controller"], row["capture"], flush=True)
    files = [HERE / "pair.v", HERE / "timing.tcl", HERE / "limits.tcl", HERE / "connect.py", MANIFEST]
    sta = (pair / next(iter(libs)) / "0/sta.log").read_text().split(" Copyright")[0]
    data = dict(controller=controller, sensor=sensor, sta=sta, reference_ps=REFERENCE_PS,
                period_error_ps=PERIOD_ERROR_PS, half_error_ps=HALF_ERROR_PS,
                uncertainty_ps=UNCERTAINTY_PS, link_ohm=LINK_R_OHM, link_ff=float(LINK_C_PF * 1000),
                inputs=inputs, sha256={p.name: digest(p) for p in files},
                endpoints={k: len(v) for k, v in parts.items()}, corners=results)
    dump(pair / "results.json", data)
    print(pair / "results.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("controller", type=Path)
    parser.add_argument("monitor", type=Path)
    args = parser.parse_args()
    analyze(args.controller.resolve(), args.monitor.resolve())
