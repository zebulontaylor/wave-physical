#!/usr/bin/env python3
"""Verify four-tap training, clock handoff and the launch index of each tile result."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from pvt.closedloop import control
from pvt.closedloop.build import (ARCHIVES, BOUNDS, DATAPATHS, LIBRARIES, MIXED, SAMPLES, TABLES,
                                  bench, controller, presets, read, regenerate, selections, sources)
from pvt.gate.check import inputs, rows, witness
from pvt.gate.assemble import digest, dump, pins, require
from calibration.divider import error as interval_error
from check_run import clock_trace, events
import vcs


def observed(ref, start):
    """At reference edge i+k+1 the controller sees the taps captured at i+k."""
    level = ref[start][1]
    samples = [int(ref[start + k + 1][2], 2) for k in range(1, 11)]
    reached = samples if level == "1" else [value ^ 15 for value in samples]
    counts = [next((k for k, value in enumerate(reached, 1) if value & (1 << b)), None)
              for b in range(4)]
    for k, value in enumerate(reached, 1):
        if value != sum(1 << b for b, count in enumerate(counts) if count is not None and count <= k):
            raise ValueError(f"tap reverted during measurement at capture {k}")
    return dict(launch_ref_fs=ref[start][0], level=int(level), taps=samples, counts=counts)


def sensor_trace(trace, clocks, timing, stopped, routed=False, paths=None):
    """Check every sensor clock, transition and aperture after the initial low flush."""
    ref, launches = trace["R"], trace["L"]
    if any(t != (2*i+1)*5_000_000 or len(pair) != 4 for i, (t, _, pair) in enumerate(ref)):
        raise ValueError("irregular 10 ns reference or incomplete tap samples")
    if len(launches) not in (len(ref), len(ref)-1):
        raise ValueError("missing sensor launch clocks")
    for i, (t, level) in enumerate(launches):
        if t != ref[i][0] + clocks["launch"] or level != ref[i][1]:
            raise ValueError(f"wrong sensor launch at {t} fs")
    changes = [i for i in range(3, len(launches)) if launches[i][1] != launches[i-1][1]]
    if [launches[i][1] for i in changes] != ["1", "0"] * (2 if stopped else 4):
        raise ValueError("expected two probe pairs per measurement")
    if len(trace["RESET"]) != 1 or trace["RESET"][0] != (30_000_000,):
        raise ValueError("unexpected reset sequence")
    for burst in range(len(changes)//4):
        start = trace["UNLOCK"][0][0] if burst else trace["RESET"][0][0]
        after = next(i for i, row in enumerate(ref) if row[0] > start)
        # Two synchronizer clocks and 13 flush clocks precede the launch.
        if changes[4*burst:4*burst+4] != [after + 15 + 13*j for j in range(4)]:
            raise ValueError("incorrect probe start or duration")
        marker = trace["FAULT"][0][0] if stopped else trace["REQUEST"][burst][0]
        if not reference_edge(marker, ref[after + (67 if stopped else 68)][0], routed):
            raise ValueError("wrong fault or request edge")
    first = changes[0] - 1
    measurements = {}
    for b, inst in enumerate(SAMPLES):
        captures = [(t, value) for t, bit, value in trace["C"] if bit == str(b)]
        if len(captures) not in (len(ref), len(ref)-1):
            raise ValueError(f"missing {inst} edges")
        delays = [(t, value) for t, bit, value in trace["D"] if bit == str(b)]
        transitions = [(t, value) for t, value in delays if t >= ref[first][0]]
        for i, (t, value) in zip(changes, transitions, strict=True):
            delay = t - ref[i][0] - clocks[inst]
            edge = "rise" if launches[i][1] == "1" else "fall"
            key = f"{inst}/D:{edge}"
            row = timing[key]
            exact, arcs = paths[key] if paths is not None else (delay, 0)
            if delay != exact or value != launches[i][1]:
                raise ValueError(f"{inst} {edge} disagrees with its SDF path at {t} fs")
            # Each six-decimal ns SDF arc contributes at most half a femtosecond
            # of rounding relative to the full-precision STA path.
            distance = max(row["early_ps"]*1000 - delay, delay - row["late_ps"]*1000)
            if 2 * distance > arcs:
                raise ValueError(f"{inst} {edge} arrival {delay} fs outside routed bounds")
        records = [(t, f"D {t} {value}") for t, value in delays]
        for i in range(first, len(ref)-1):
            t, value = captures[i]
            if t != ref[i][0] + clocks[inst] or value != ref[i+1][2][3-b]:
                raise ValueError(f"{inst} clock or registered sample mismatch at {t} fs")
            records.append((t, f"C {t} {i-first} {value}"))
        margins = {}
        for value, edge in (("1", "rise"), ("0", "fall")):
            row = timing[f"{inst}/D:{edge}"]
            margins[value] = [1000 * max(0, row[k] + 20) for k in ("setup_ps", "hold_ps")]
        end = ref[-1][0]
        lines = [line for time, line in sorted(records) if time <= end]
        measurements[inst] = pins.inspect(lines + [f"E {end}"], margins, 10000, len(ref)-first-1)
    return [observed(ref, i) for i in changes], measurements


def challenges(trace):
    checks = sorted((int(index), request, fault) for _, index, request, fault in trace["TEST"])
    if checks != [(0, "1", "0")] + [(i, "0", "1") for i in range(1, 6)]:
        raise ValueError("missing or incorrect challenge responses")


def stopped_case(trace, sim):
    if any(trace[key] for key in ("REQUEST", "RUN", "LOCK", "CLK", "RETUNE")):
        raise ValueError("unsupported monitor reading enabled the source")
    (fault,), = trace["FAULT"]
    (end,), = trace["PARKED"]
    if end - fault < 150_000_000 or not re.search(r"^PASS gate_tb safe_stop=1 checked=0$", sim, re.M):
        raise ValueError("missing or truncated fault observation interval")
    return dict(fault_fs=fault, parked_fs=end)


def launch_budget(path, table, period):
    """Charge the same short half-cycle and launch skew as the input timing grid."""
    def error(ps):
        return interval_error(ps, table["jitter_ps"], table["drift_ppm"])
    half = 1000 * (period // 2 - error(period // 2))
    margins = dict(setup_fs=half - 1000 * error(period) - path["launch_setup_fs"],
                   hold_fs=half - path["launch_hold_fs"])
    if min(margins.values()) <= 0:
        raise ValueError("insufficient input aperture for the selected preset")
    return margins


def check_case(trial, logs, name, tag, info, monitor, timing, sensor, table, result, vectors):
    base = f"../gate/{name}/"
    scopes = {base + tag + ".sdf": "gate_tb.dut", base + "sensor_" + tag + ".sdf": "gate_tb.sensor"}
    if "control" in info:
        scopes[base + "control_" + tag + ".sdf"] = "gate_tb.control"
    vcs.check_annotation((logs / f"compile_{tag}.log").read_text(), scopes)
    result["annotation"] = info["annotation"][tag]
    coverage = result["sensor_annotation"] = monitor["annotation"][tag]
    if (result["annotation"]["flops"] != len(info["launches"]) + len(info["captures"])
            or coverage["flops"] != 5):
        raise ValueError("unexpected tile or monitor register count")
    sdf = trial / f"sensor_{tag}.sdf"
    require(sdf, coverage["sdf_sha256"])
    tap_clocks = pins.clock_insertions(sdf.read_text(), ["launch", *SAMPLES])
    clocks = pins.load_clocks(trial, logs, tag, info)
    trace = events(logs / f"{tag}_calibration.log")
    sim = (logs / f"{tag}.log").read_text()
    if "control" in info:
        result["sample_clocks_fs"] = control.check_samples(trace, trial, tag, info["control"])
        result["control_annotation"] = info["control"]["annotation"][tag]
    challenges(trace)
    result["challenges"] = len(trace["TEST"])
    expected = selections(table).get(tag)
    failure = re.findall(r"^Launch (\d+) output (\d+) Q=([01xz]) expected=([01]) "
                         r"on edge (\d+) at (\d+) fs$", sim, re.M)
    if failure:
        period = int(trace["REQUEST"][0][2])
        bad = witness(logs, tag, info, failure[0], trace["CLK"][0][0], clocks, period)
        result.update(first_bad_launch=bad, checked=bad["index"])
        raise ValueError("wrong receiver Q")
    paths = control.sensor_paths(sdf.read_text(), SAMPLES)
    samples, result["sensor_pins"] = sensor_trace(trace, tap_clocks, rows(sensor, tag, SAMPLES),
                                                   expected is None, "control" in info, paths)
    result["samples"] = samples
    counts = result["counts"] = samples[0]["counts"]
    if any(s["counts"] != table["corners"][tag]["counts"] for s in samples):
        raise ValueError("observed sensor indices differ from the routed monitor")
    matching = [row for row in table["entries"] if row["counts"] == counts]
    if expected is None:
        if matching:
            raise ValueError("unsupported measurement aliases a known signature")
        result.update(outcome="stopped", calibration=stopped_case(trace, sim))
        return
    if matching != [expected] or trace["FAULT"]:
        raise ValueError(f"calibration disagrees with the measured bin {counts}")
    cal = result["calibration"] = clock_trace(trace, table, info["words"], codes=presets(table))
    period = cal["period_ps"]
    if (cal["clk_code"], period) != (expected["clk_code"], expected["period_ps"]):
        raise ValueError("wrong code or period for measured taps")
    marker = (rf"^PASS gate_tb period_ps={period} expect_cycles=2 "
              r"checked=10000 other_epoch_mismatches=([1-9]\d*)$")
    mismatch, = re.findall(marker, sim, re.M)
    result.update(checked=10000, restart_words=4, period_ps=period, clk_code=cal["clk_code"],
                  other_epoch_mismatches=int(mismatch))
    pins.check_case(logs, tag, period, 2, info, rows(timing, tag, info["captures"]),
                    20, clocks, result, cal["first_source_fs"], vectors)
    if table["design"] == "tile_r3":
        # The launch tree includes a deliberate clock delay. check_case above
        # matched the first and last edge of each launch pin against its SDF.
        skew = [clocks[pin] - clocks[info["captures"][0]] for pin in info["launches"]]
        path = read(DATAPATHS["tile_r3"])["corners"][tag]
        result["launch"] = dict(min_skew_fs=min(skew), max_skew_fs=max(skew),
                                **launch_budget(path, table, period))
    result["outcome"] = "pass" if result["passed"] else "pin_violation"


def check(trial, logs):
    info = read(trial / "manifest.json")
    cases = read(trial / "pvt_cases.json")
    name = inputs(trial, logs, info)
    table = read(trial / "table.json")
    monitor = read(trial / "sensor_manifest.json")
    timing = read(trial / "timing.json")
    sensor = read(trial / "sensor_timing.json")
    pins.validate(timing)
    pins.validate(sensor)
    expected = selections(table)
    stops = read(trial / "pvt_stops.json") if "pvt_stops.json" in info["sha256"] else []
    if stops != [tag for tag in cases if tag not in expected]:
        raise ValueError("unexpected list of unsupported cases")
    if (info["controller"] != "pvt_closedloop" or info["words"] != 10000
            or not info["check_launch_clocks"] or monitor["captures"] != SAMPLES
            or (trial / "gate_tb.sv").read_text() != bench(name, info, cases, table)
            or not control.verify_source((trial / "controller.sv").read_text(), controller(table), info)):
        raise ValueError("unexpected controller or bench configuration")
    _, vectors = pins.banks(trial, info)
    reports = {}
    for tag in cases:
        result = reports[tag] = dict(passed=True, first_bad_launch=None, pins={}, checked=0,
                                     restart_words=0, period_ps=None, clk_code=None)
        try:
            check_case(trial, logs, name, tag, info, monitor, timing, sensor, table, result, vectors)
        except (OSError, IndexError, KeyError, ValueError, TypeError, StopIteration) as error:
            pins.record_error(result, str(error) or "incomplete simulation")
            result["outcome"] = "invalid"
    return reports


def main(trial, logs, *, output="pin_checks.json"):
    reports = check(trial, logs)
    dump(logs / output, reports)
    for tag, r in reports.items():
        detail = r.get("errors", [""])[0]
        print(f"{tag} {r['outcome']} taps={r.get('counts')} code={r['clk_code']} "
              f"period_ps={r['period_ps']} checked={r['checked']} restart={r['restart_words']} {detail}")
    return int(any(not r["passed"] for r in reports.values()))


STALL = "ss_n40C_1v28"


def stalled_case(logs, result):
    """Preserve the observed out-of-range timeout separately from a fault response."""
    sim = (logs / f"{STALL}.log").read_text()
    path = logs / f"{STALL}_calibration.log"
    trace = events(path)
    ref = trace["R"]
    timeout = len(ref) * 10_000_000
    if (result["errors"] != ["expected two probe pairs per measurement"]
            or f"at time {timeout} fs\nClock or data stalled, captures done=" + "0"*40 not in sim
            or any(trace[k] for k in ("REQUEST", "CLK", "LOCK", "RUN", "FAULT", "PARKED"))):
        raise ValueError("different stall or unexpected source activity")
    changes = [i for i in range(3, len(ref)) if ref[i][1] != ref[i-1][1]]
    if changes != list(range(18, len(ref), 13)):
        raise ValueError("the stalled probe did not continue with the original cadence")
    counts = observed(ref, changes[0])["counts"]
    if any(observed(ref, i)["counts"] != counts for i in changes if i+11 < len(ref)):
        raise ValueError("unstable measurements during the stall")
    result.update(outcome="stalled", counts=counts,
                  calibration=dict(timeout_fs=timeout, reference_edges=len(ref),
                                   probe_transitions=len(changes), requests=0, faults=0,
                                   clock_edges=0, trace_sha256=digest(path)))


def replay_record(logs, original, reports):
    """Keep the initial integer-ps failure and require exact replay of all pin logs."""
    tag = "ff_n40C_1v76"
    old = original[tag]
    if (old["passed"] or old["errors"] != ["sample1 rise arrival 8915002 fs outside routed bounds"]
            or original.keys() != reports.keys() or any(original[k] != reports[k] for k in reports if k != tag)
            or not all(row["passed"] for row in reports.values())):
        raise ValueError("replay differs beyond the observed SDF rounding case")
    sdf = (logs / f"sensor_{tag}.sdf").read_text()
    delay, arcs = control.sensor_paths(sdf, SAMPLES)["sample1/D:rise"]
    path = logs / "pin_replay.json"
    dump(path, reports)
    return dict(tag=tag, pin="sample1/D:rise", delay_fs=delay, arcs=arcs,
                original_sha256=digest(logs / "pin_checks.json"), replay_sha256=digest(path))


def collect(logs, *, stalled=False, replay=False):
    """Save compact measurements only after replaying the full CAE traces."""
    text = (logs / "summary.log").read_text()
    regression, validation = (3 if stalled else 0), int(stalled or replay)
    if (f"VCS {vcs.BASELINE}  top gate_tb" not in text
            or f"Regression exit code {regression}\n" not in text
            or f"Log transfer exit code 0, validation exit code {validation}" not in text
            or re.findall(r"^FAIL (.+)$", text, re.M) != ([f"{STALL}: 3"] if stalled else [])):
        raise ValueError("unexpected VCS version, regression, transfer or pin status")
    reports = check(logs, logs)
    original = read(logs / "pin_checks.json")
    failed = {tag for tag, r in reports.items() if not r["passed"]}
    if (not replay and reports != original) or failed != ({STALL} if stalled else set()):
        raise ValueError("saved pin results differ from the replayed traces")
    info = read(logs / "manifest.json")
    settings = read(logs / "table.json")
    data = dict(design=settings["design"], trial=inputs(logs, logs, info),
                run=logs.name, vcs=vcs.BASELINE, seed=info["seed"],
                summary_sha256=digest(logs / "summary.log"), corners={})
    if settings.get("monitor") in MIXED:
        data.update({key: settings[key] for key in
                     ("monitor", "data_ocv_ppm", "skew_ps", "launch_bank_ppm")})
        if "profile" in settings:
            data["profile"] = settings["profile"]
    data["sha256"] = {file: info["sha256"][file] for file in
                      ("gate_tb.sv", "controller.sv", "routed.v", "sensor.v", "table.json")}
    if "control" in info:
        # controller.sv bundles the reference RTL, bridge and routed netlist.
        # Keep the hashes separate for checking against the two source trees.
        del data["sha256"]["controller.sv"]
        rtl = controller(read(logs / "table.json"))
        data["sha256"].update({"rtl.sv": sha256(rtl.encode()).hexdigest(),
                               "control.v": info["control"]["netlist_sha256"]})
    if "custom" in info:
        data["sha256"]["vectors.hex"] = info["sha256"]["vectors.hex"]
    if stalled:
        stalled_case(logs, reports[STALL])
    for tag, result in reports.items():
        case = {k: result[k] for k in ("outcome", "counts", "clk_code", "period_ps", "checked",
                                        "restart_words", "challenges", "calibration")}
        case.update(lib_sha256=info["source_sha256"][f"sky130_fd_sc_hd__{tag}.lib"],
                    sdf_sha256=result["annotation"]["sdf_sha256"],
                    sensor_sdf_sha256=result["sensor_annotation"]["sdf_sha256"],
                    other_epoch_mismatches=result.get("other_epoch_mismatches", 0),
                    receiver_captures=sum(pin["captures"] for pin in result["pins"].values()))
        if "launch" in result:
            case["launch"] = result["launch"]
        if "control" in info:
            case["control_sdf_sha256"] = result["control_annotation"]["sdf_sha256"]
            case["sample_clocks_fs"] = result["sample_clocks_fs"]
        data["corners"][tag] = case
    if stalled:
        data.update(regression_exit_code=regression, validation_exit_code=validation,
                    excluded={tag: data["corners"].pop(tag) for tag in (STALL, "ss_n40C_1v35")})
    if replay:
        data.update(regression_exit_code=regression, validation_exit_code=validation,
                    replay=replay_record(logs, original, reports))
    verify_saved(data)
    return data


def reference_edge(actual, target, routed):
    """RTL changes at the reference edge. Routed outputs include insertion and clock-to-Q."""
    return target < actual < target + 10_000_000 if routed else actual == target


def verify_saved(data):
    """Bind the clock histories to the saved layouts, SDFs and controller."""
    design = data["design"]
    legacy = read(ARCHIVES[design] / "manifest.json")
    variant = data.get("monitor")
    if variant is not None and variant not in MIXED:
        raise ValueError("unknown alternate monitor")
    preset_file = TABLES[design]
    bounds = BOUNDS
    gate_file = HERE.parent / "control/manifest.json"
    if variant:
        suffix = "_fastest" if data.get("profile") == "fastest" else ""
        preset_file = preset_file.parent / variant / (design + suffix + ".json")
        bounds = bounds.with_name(variant + ".json")
        gate_file = gate_file.with_name(variant + "_manifest.json")
    table = read(preset_file)
    if any(data.get(k) != table.get(k) for k in
           ("monitor", "profile", "data_ocv_ppm", "skew_ps", "launch_bank_ppm")):
        raise ValueError("different monitor or variation budget")
    if data.get("profile") == "fastest" and any(
            row["period_ps"] != min(row["grid_ps"]) for row in table["entries"]):
        raise ValueError("the fastest preset must use the minimum joint legal period")
    if variant and regenerate(table, bounds) != table:
        raise ValueError("mixed monitor table disagrees with the archived variation limits")
    sensor, tile = read(bounds), read(DATAPATHS[design])
    libs = read(LIBRARIES)["corners"]
    routed = "control.v" in data["sha256"]
    required = {tag for tag, lib in libs.items() if not routed or lib["in_range"]}
    if (data["vcs"] != vcs.BASELINE or data["seed"] != legacy["seed"]
            or set(data["corners"]) != required or not re.fullmatch("[0-9a-f]{64}", data["summary_sha256"])):
        raise ValueError("different VCS, seed, trial summary or library set")
    if routed:
        gate = read(gate_file)
        control.verify_rtl(gate, sources(table))
        legacy["control"] = dict(samples=[gate["tap_registers"][f"taps[{i}]"] for i in range(4)])
    excluded = data.get("excluded", {})
    if excluded and (not routed or variant or design != "tile_cm3100"
                     or set(excluded) != set(libs) - required
                     or (data["regression_exit_code"], data["validation_exit_code"]) != (3, 1)):
        raise ValueError("incorrect out-of-range failure record")
    if "replay" in data:
        replay = data["replay"]
        if (not routed or data.get("profile") != "fastest"
                or (data["regression_exit_code"], data["validation_exit_code"]) != (0, 1)
                or replay["tag"] != "ff_n40C_1v76" or replay["pin"] != "sample1/D:rise"
                or (replay["delay_fs"], replay["arcs"]) != (8915002, 92)
                or replay["original_sha256"] == replay["replay_sha256"]
                or any(not re.fullmatch("[0-9a-f]{64}", replay[k])
                       for k in ("original_sha256", "replay_sha256"))):
            raise ValueError("incorrect SDF replay evidence")
    records = {**data["corners"], **excluded}
    source = bench(data["trial"], legacy, sorted(records), table)
    hashes = {"routed.v": tile["sha256"]["routed.v"], "sensor.v": sensor["sha256"]["routed.v"],
              "gate_tb.sv": sha256(source.encode()).hexdigest(), "table.json": digest(preset_file),
              "controller.sv": sha256(controller(table).encode()).hexdigest()}
    if routed:
        hashes["control.v"] = gate["sha256"]["routed.v"]
        hashes["rtl.sv"] = hashes.pop("controller.sv")
    if "custom" in legacy:
        hashes["vectors.hex"] = legacy["sha256"]["vectors.hex"]
    if data["sha256"] != hashes:
        raise ValueError("changed bench, table, RTL or routed layout")
    supported = selections(table)
    mismatches = set()
    for tag, row in records.items():
        cal = row["calibration"]
        taps, path = sensor["corners"][tag], tile["corners"][tag]
        if (row["lib_sha256"] != libs[tag]["sha256"] or row["sdf_sha256"] != path["sdf_sha256"]
                or row["sensor_sdf_sha256"] != taps["sdf_sha256"] or row["challenges"] != 6
                or row["counts"] != taps["capture_cycles"]):
            raise ValueError(f"{tag} disagrees with the monitor or tile")
        if routed and (row["lib_sha256"] != gate["source_sha256"][libs[tag]["file"]]
                       or row["control_sdf_sha256"] != gate["annotation"][tag]["sdf_sha256"]
                       or set(row["sample_clocks_fs"]) != set(legacy["control"]["samples"])
                       or min(row["sample_clocks_fs"].values()) <= 0):
            raise ValueError(f"{tag} incorrect routed controller annotation")
        totals = (row["outcome"], row["checked"], row["restart_words"], row["receiver_captures"])
        setting = (row["clk_code"], row["period_ps"])
        if tag == STALL and tag in excluded:
            if (tag in supported or totals != ("stalled", 0, 0, 0) or setting != (None, None)
                    or cal["timeout_fs"] != 1_001_100_000_000 or cal["reference_edges"] != 100_110
                    or cal["probe_transitions"] != len(range(18, cal["reference_edges"], 13))
                    or any(cal[k] != 0 for k in ("faults", "requests", "clock_edges"))
                    or not re.fullmatch("[0-9a-f]{64}", cal["trace_sha256"])):
                raise ValueError("missing or different cold 1.28 V timeout")
            continue
        if not libs[tag]["in_range"]:
            if (tag in supported or totals != ("stopped", 0, 0, 0) or setting != (None, None)
                    or row["other_epoch_mismatches"] != 0 or not reference_edge(cal["fault_fs"], 705_000_000, routed)
                    or cal["parked_fs"] - cal["fault_fs"] < 150_000_000):
                raise ValueError(f"{tag} lacks a clean stop")
            continue
        expected = supported[tag]
        period = expected["period_ps"]
        if (totals != ("pass", 10000, 4, 10000 * len(legacy["captures"])) or row["counts"] != expected["counts"]
                or setting != (expected["clk_code"], period) or period not in path["grid_ps"]
                or setting != (cal["clk_code"], cal["period_ps"]) or cal["drain_cycles"] != 3
                or cal["reference_ps"] != 10000 or cal["restart_words"] != 4
                or not 0 < row["other_epoch_mismatches"] <= 9998):
            raise ValueError(f"{tag} incorrect launch count, clock or result index")
        if design == "tile_r3":
            launch = row["launch"]
            if (not 0 < launch["min_skew_fs"] <= launch["max_skew_fs"] < period*500
                    or any(launch[k] != v for k, v in launch_budget(path, table, period).items())):
                raise ValueError(f"{tag} wrong input window for delayed launch clocks")
        mismatches.add(row["other_epoch_mismatches"])
        if (cal["reset_release_fs"] != 30_000_000 or not reference_edge(cal["request_fs"], 715_000_000, routed)
                or not cal["first_source_fs"] + 10001*period*1000 < cal["recalibrate_fs"]
                < cal["drained_fs"] < cal["stop_fs"] < cal["unlock_fs"] < cal["next_request_fs"]):
            raise ValueError(f"{tag} invalid startup or drain")
        for prefix, first in (("", "first_source_fs"), ("next_", "restart_fs")):
            request, lock, run = [cal[prefix + event + "_fs"] for event in ("request", "lock", "run")]
            raw = lock + 500*period
            cycles = (run - raw) // (1000*period) + 1
            run_edge = (lock - 5_000_000) // 10_000_000 * 10_000_000 + 45_000_000
            if (lock - request != 40_137_000 or not reference_edge(run, run_edge, routed)
                    or cal[first] != raw + (cycles + 2)*1000*period):
                raise ValueError(f"{tag} invalid request, lock or bridge timing")
    if len(mismatches) != 1:
        raise ValueError("the common stream must give the same wrong-index count in every burst")


def archive(name, design, *, routed=False, monitor=None, profile=None):
    data = read(HERE / name)
    if (data["design"] != design or data.get("monitor") != monitor or data.get("profile") != profile
            or ("control.v" in data["sha256"]) != routed):
        raise ValueError(f"wrong design, monitor or controller in {name}")
    verify_saved(data)
    print(f"PASS {name} at {len(data['corners'])} library points")
    if data.get("excluded"):
        print(f"{name} retains the 1.28 V timeout outside this set (regression exit 3)")
    if data.get("replay"):
        print(f"{name} retains the first pin check (exit 1) and the exact SDF replay")
    return data


def compare_controllers(rtl, routed):
    """Clock insertion changes the timestamps but must preserve the preset and word index."""
    for tag, measured in routed["corners"].items():
        reference = rtl["corners"][tag]
        for key in ("outcome", "counts", "clk_code", "period_ps", "checked", "restart_words",
                    "other_epoch_mismatches", "receiver_captures", "launch"):
            if reference.get(key) != measured.get(key):
                raise ValueError(f"{tag} changed {key} after routing the controller")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--saved", action="store_true", help="check the archived measurements offline")
    mode.add_argument("--collect", type=Path, metavar="LOGS", help="recheck the CAE run and print JSON")
    mode.add_argument("--collect-stall", type=Path, metavar="LOGS",
                      help="replay the failed tile run and retain its 1.28 V timeout and exit codes")
    mode.add_argument("--collect-replay", type=Path, metavar="LOGS",
                      help="replay the mixed monitor run that failed the integer-ps arrival check")
    mode.add_argument("--logs", type=Path, help="recheck the retrieved logs and write pin_replay.json")
    args = parser.parse_args()
    try:
        if args.saved:
            for design in TABLES:
                name = "results.json" if design == "tile_cm3100" else design + ".json"
                rtl = archive(name, design)
                if design in ("tile_cm3100", "tile_r3"):
                    routed = archive(f"routed_{design}.json", design, routed=True)
                    compare_controllers(rtl, routed)
            mixed = archive("mixed4r/tile_r3_fastest.json", "tile_r3", routed=True,
                            monitor="mixed4r", profile="fastest")
            if "replay" not in mixed:
                raise ValueError("the eleven-code report must retain its initial validation failure")
        elif args.collect or args.collect_stall or args.collect_replay:
            print(json.dumps(collect(args.collect or args.collect_stall or args.collect_replay,
                                     stalled=bool(args.collect_stall), replay=bool(args.collect_replay)), indent=2))
        else:
            sys.exit(main(args.logs, args.logs, output="pin_replay.json"))
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
