#!/usr/bin/env python3
"""Check the sensor observations, clock handoff and continuously launched arithmetic."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from prepare import TAGS, digest, validate_table
from gate import check as pins
import vcs


def events(path):
    parsed = defaultdict(list)
    previous = 0
    for line in path.read_text().splitlines():
        kind, time, *values = line.split()
        if int(time) < previous:
            raise ValueError(f"out of order events at {time} fs")
        previous = int(time)
        parsed[kind].append((previous, *values))
    return parsed


def clock_trace(trace, table, words, *, codes=None):
    """Reconstruct the two active intervals without using the library name."""
    if codes is None:
        codes = validate_table(table)
    latency = table.get("capture_cycles", 2)
    tail = latency + 1
    (reset,), = trace["RESET"]
    (req, code, setting), (req2, code2, setting2) = trace["REQUEST"]
    period = int(setting)
    if (code, setting) != (code2, setting2) or codes.get(int(code)) != period:
        raise ValueError("source period disagrees with requested code")
    (lock,), (lock2,) = trace["LOCK"]
    (run,), (run2,) = trace["RUN"]
    (retune,), = trace["RETUNE"]
    (drain,), = trace["DRAIN"]
    (stop,), = trace["STOP"]
    (unlock,), = trace["UNLOCK"]
    if not reset < req < lock < run < retune < drain < stop < unlock < req2 < lock2 < run2:
        raise ValueError("unexpected lock, run or drain sequence")
    before = [r for r in trace["CLK"] if r[0] < stop]
    after = trace["CLK"][len(before):]
    for burst, request, locked, start, count in ((before, req, lock, run, words + latency + tail),
                                                  (after, req2, lock2, run2, 4 + latency)):
        if locked - request != 1000 * (4 * table["reference_ps"] + 137):
            raise ValueError("unexpected lock delay")
        # The first raw rising edge after run starts the two-flop synchronizer.
        raw = locked + 500 * period
        cycles = (start - raw) // (1000 * period) + 1
        expected = raw + (cycles + 2) * 1000 * period
        if len(burst) % 2 or len(burst) < count * 2 or burst[0][0] != expected:
            raise ValueError("incomplete clock burst or incorrect bridge latency")
        for i, (time, value, enabled) in enumerate(burst):
            if value != str(1 - i % 2) or time != burst[0][0] + 500 * period * i:
                raise ValueError(f"runt or missing pulse at {time} fs")
            if not i % 2 and enabled != str(int(time <= drain - period * 1000 * tail or time > run2)):
                raise ValueError(f"wrong launch enable at {time} fs")
    if before[-2][0] != drain or before[2 * (words + latency - 1)][0] >= retune:
        raise ValueError(f"clock did not drain {tail} cycles after the last enabled launch")
    return dict(clk_code=int(code), period_ps=period, reference_ps=table["reference_ps"],
                reset_release_fs=reset, request_fs=req, lock_fs=lock, run_fs=run,
                first_source_fs=before[0][0], recalibrate_fs=retune, drained_fs=drain,
                stop_fs=stop, unlock_fs=unlock, next_request_fs=req2, next_lock_fs=lock2,
                next_run_fs=run2, restart_fs=after[0][0], drain_cycles=tail, restart_words=4)


def rows_for(timing, tag, captures):
    corner, = [c for c in timing["corners"] if c["name"].startswith(tag + "_")]
    rows = {r["name"]: r for r in corner["endpoints"]}
    if rows.keys() != {f"{pin}/D:{edge}" for pin in captures for edge in ("rise", "fall")}:
        raise ValueError(f"{tag}: timing data disagrees with receiver bank")
    return rows


def sensor_trace(trace, clocks, rows, uncertainty, calibration, table):
    """Compare the actual two D inputs with the registered value at the controller."""
    ref = trace["R"]
    t = table["reference_ps"]
    # One last reference edge can still be propagating through the sensor tree.
    if any(time != (2*i + 1) * 500 * t for i, (time, _, _) in enumerate(ref)):
        raise ValueError("irregular reference period")
    launches = trace["L"]
    if len(launches) not in (len(ref) - 1, len(ref)):
        raise ValueError("missing sensor launch edges")
    for i, (time, level) in enumerate(launches):
        if time != ref[i][0] + clocks["launch"] or level != ref[i][1]:
            raise ValueError(f"wrong sensor launch at {time} fs")
    changes = [i for i in range(1, len(launches)) if launches[i][1] != launches[i-1][1]]
    if [launches[i][1] for i in changes] != ["1", "0", "1", "0"]:
        raise ValueError("expected rising and falling probes in both calibrations")
    if any(changes[i+1] - changes[i] != table["hold_cycles"] for i in (0, 2)):
        raise ValueError("unexpected sensor pulse length")
    first = changes[0] - 1
    checked = {}
    for b in range(2):
        inst = f"sample{b}"
        captures = [(time, value) for time, bit, value in trace["C"] if bit == str(b)]
        if len(captures) not in (len(ref) - 1, len(ref)):
            raise ValueError(f"missing {inst} clock edges")
        margins = {}
        for level, edge in (("0", "fall"), ("1", "rise")):
            row = rows[f"{inst}/D:{edge}"]
            margins[level] = [1000 * max(0, row[k] + uncertainty) for k in ("setup_ps", "hold_ps")]
        # Each path is a chain. One input edge must produce exactly one
        # transition inside the routed arrival bounds, including clock skew.
        transitions = [(time, val) for time, bit, val in trace["D"] if bit == str(b)]
        observed = [(time, val) for time, val in transitions if time >= ref[first][0]]
        for i, (time, val) in zip(changes, observed, strict=True):
            delay = time - ref[i][0] - clocks[inst]
            edge = "rise" if launches[i][1] == "1" else "fall"
            row = rows[f"{inst}/D:{edge}"]
            if (val != launches[i][1]
                    or not row["early_ps"] * 1000 <= delay <= row["late_ps"] * 1000):
                raise ValueError(f"{inst} {edge} delay {delay} fs disagrees with routed timing")
        # After the initial low flush, test all captures through the restart.
        records = [(time, f"D {time} {val}") for time, val in transitions]
        for i in range(first, len(ref) - 1):
            time, value = captures[i]
            if time != ref[i][0] + clocks[inst] or value != ref[i + 1][2][1-b]:
                raise ValueError(f"{inst} clock or registered sample mismatch at {time} fs")
            records.append((time, f"C {time} {i-first} {value}"))
        end = ref[-1][0]
        lines = [line for time, line in sorted(records) if time <= end]
        checked[inst] = pins.inspect(lines + [f"E {end}"], margins, t, len(ref) - 1 - first)
    samples = []
    for n, i in enumerate(changes):
        launch, level = launches[i]
        time, _, pair = ref[i + 2]
        taps = int(pair, 2)
        normalized = taps if level == "1" else 3 ^ taps
        entry, = [r for r in table["entries"] if r["lo"] <= normalized <= r["hi"]]
        if entry["clk_code"] != calibration["clk_code"]:
            raise ValueError(f"clock request disagrees with {pair} at {time} fs")
        start, end = (("reset_release_fs", "request_fs") if n < 2 else ("unlock_fs", "next_request_fs"))
        if not calibration[start] < launch < time < calibration[end]:
            raise ValueError("probe outside calibration interval")
        samples.append(dict(level=int(level), launch_fs=launch, observation_fs=time,
                            edge_fs=[ref[i+1][0] + clocks[f"sample{b}"] for b in range(2)],
                            taps=taps, normalized=normalized))
    return samples, checked


def inputs(trial, logs, manifest, monitor, table):
    hashes = {**manifest["sha256"], "manifest.json": digest(trial / "manifest.json")}
    staged = {}
    directories = set()
    for filename in ("inputs.sha256", "checks.sha256"):
        for line in (logs / filename).read_text().splitlines():
            checksum, raw = line.split()
            path = Path(raw)
            if path.name in staged:
                raise ValueError(f"repeated input {raw}")
            staged[path.name] = checksum
            directories.add(path.parent)
    if staged != hashes:
        raise ValueError("staged inputs differ from manifest")
    folder, = directories
    if not re.fullmatch(r"build/gate/[\w][\w.-]*", str(folder)):
        raise ValueError("unexpected trial path")
    for name, checksum in hashes.items():
        if digest(trial / name) != checksum:
            raise ValueError(f"changed evidence {name}")
    for name in ("timing.json", "directional.json", "routed.v", *(tag + ".sdf" for tag in TAGS)):
        if table["sha256"][name] != hashes[name]:
            raise ValueError(f"stale calibration table for {name}")
    if (table["sha256"]["sensor_routed.v"] != hashes["sensor.v"]
            or monitor["sha256"]["routed.v"] != hashes["sensor.v"]
            or monitor["sha256"]["timing.json"] != hashes["sensor_timing.json"]):
        raise ValueError("sensor export changed")
    return hashes, folder.name


def check(trial, logs):
    manifest = pins.read(trial / "manifest.json")
    monitor = pins.read(trial / "sensor_manifest.json")
    table = pins.read(trial / "table.json")
    timing = pins.read(trial / "timing.json")
    sensor = pins.read(trial / "sensor_timing.json")
    pins.validate(timing)
    pins.validate(sensor)
    hashes, name = inputs(trial, logs, manifest, monitor, table)
    latency = table.get("capture_cycles", 2)
    if "capture_cycles" in table or "capture_cycles.txt" in hashes:
        if (latency != 3 or "capture_cycles.txt" not in hashes
                or (trial / "capture_cycles.txt").read_bytes() != b"3\n"):
            raise ValueError("staged latency differs from the calibration table")
        from closedloop.prepare import bench
        if bench(name, manifest, table) != (trial / "gate_tb.sv").read_text():
            raise ValueError("changed three-cycle receiver or bridge")
    top = manifest["top"]
    counts, vectors = pins.banks(trial, manifest)
    if (counts != (len(manifest["launches"]), 0, len(manifest["captures"]))
            or manifest["middles"] or not manifest["check_launch_clocks"] or manifest["words"] != 10000):
        raise ValueError("incomplete arithmetic banks or stimulus")
    reports = {}
    for tag in TAGS:
        result = dict(top=top, expected_latency=latency, seed=manifest["seed"], words=manifest["words"],
                      sha256=hashes, passed=True, first_bad_launch=None, pins={})
        reports[tag] = result
        try:
            base = f"../gate/{name}/"
            vcs.check_annotation((logs / f"compile_{tag}.log").read_text(),
                                 {base + tag + ".sdf": "gate_tb.dut",
                                  base + "sensor_" + tag + ".sdf": "gate_tb.sensor"})
            result["annotation"] = manifest["annotation"][tag]
            result["sensor_annotation"] = monitor["annotation"][tag]
            if (result["annotation"]["flops"] != sum(counts)
                    or result["sensor_annotation"]["flops"] != 3
                    or result["sensor_annotation"]["sdf_sha256"] != hashes[f"sensor_{tag}.sdf"]):
                raise ValueError("unexpected flop count or sensor SDF")
            trace = events(logs / f"{tag}_calibration.log")
            cal = result["calibration"] = clock_trace(trace, table, result["words"])
            sdf = (trial / f"sensor_{tag}.sdf").read_text()
            clocks = pins.clock_insertions(sdf, monitor["launches"] + monitor["captures"])
            rows = rows_for(sensor, tag, monitor["captures"])
            cal["samples"], result["sensor_pins"] = sensor_trace(
                trace, clocks, rows, sensor["uncertainty_ps"], cal, table)
            point, = [r for r in table["entries"] if r["tag"] == tag]
            if cal["period_ps"] != point["period_ps"]:
                raise ValueError(f"{tag} calibrated outside the characterized clock preset")
            rows = rows_for(timing, tag, manifest["captures"])
            clocks = pins.load_clocks(trial, logs, tag, manifest)
            pins.check_case(logs, tag, cal["period_ps"], latency, manifest, rows,
                            timing["uncertainty_ps"], clocks, result, cal["first_source_fs"], vectors)
            marker = (rf"^PASS gate_tb period_ps={cal['period_ps']} expect_cycles={latency} "
                      r"checked=10000 other_epoch_mismatches=([1-9]\d*)$")
            mismatch, = re.findall(marker, (logs / f"{tag}.log").read_text(), re.M)
            result["other_epoch_mismatches"] = int(mismatch)
            if latency == 3:
                from closedloop.three import check_restart
                _, answers = pins.stimulus(logs / f"{tag}_stimulus.log", top, result["words"],
                                           1000 * cal["period_ps"], vectors)
                if int(mismatch) != sum(a != b for a, b in zip(answers, answers[1:])):
                    raise ValueError("wrong adjacent-launch comparison")
                cal["restart_bits"] = check_restart(trace["RESUME"], cal, manifest, clocks, answers)
        except (OSError, IndexError, KeyError, TypeError, ValueError) as error:
            pins.record_error(result, str(error))
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    try:
        reports = check(args.trial, args.logs)
    except (OSError, KeyError, TypeError, ValueError) as error:
        reports = {"trial": dict(passed=False, errors=[str(error)])}
    (args.logs / "pin_checks.json").write_text(json.dumps(reports, indent=2) + "\n")
    for tag, result in reports.items():
        if result["passed"]:
            cal = result["calibration"]
            taps = cal["samples"][0]["normalized"]
            print(f"PASS {tag} taps={taps:02b} code={cal['clk_code']} period_ps={cal['period_ps']} "
                  f"{len(result['pins'])} pins × {result['words']} captures and four restart words")
        else:
            print(f"FAIL {tag} {result.get('first_bad_launch') or result['errors'][0]}")
    return int(any(not r["passed"] for r in reports.values()))


if __name__ == "__main__":
    sys.exit(main())
