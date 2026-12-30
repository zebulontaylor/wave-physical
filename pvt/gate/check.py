#!/usr/bin/env python3
"""Check the controller request, launch and receiver clocks, and first bad result."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.gate.assemble import (ARCHIVE, HERE, bench, corner, digest, dump, pins, prepare,
                               read, require, settings, trial as gate_trial)
from check_run import clock_trace, events, sensor_trace
import vcs


def inputs(trial, logs, info):
    staged = {}
    for source in ("inputs.sha256", "checks.sha256"):
        for line in (logs / source).read_text().splitlines():
            checksum, path = line.split()
            if path in staged:
                raise ValueError(f"duplicate input {path}")
            staged[path] = checksum
    name, = {Path(path).parent.name for path in staged}
    hashes = {**info["sha256"], "manifest.json": digest(trial / "manifest.json")}
    if staged != {f"build/gate/{name}/{file}": h for file, h in hashes.items()}:
        raise ValueError("staged inputs disagree with gate manifest")
    for file, checksum in hashes.items():
        require(trial / file, checksum)
    return name


def sample(trace, clocks):
    """Recover the first tap observations even if VCS stopped before the second burst."""
    observed = []
    launch = trace["L"]
    ref = trace["R"]
    for i in range(1, len(launch)):
        if launch[i][1] == launch[i - 1][1]:
            continue
        if (launch[i][0] != ref[i][0] + clocks["launch"] or launch[i][1] != str(1 - len(observed))
                or ref[i][1] != launch[i][1]):
            raise ValueError("unexpected probe launch")
        pair = ref[i + 2][2]
        for bit in range(2):
            edge = ref[i + 1][0] + clocks[f"sample{bit}"]
            if (edge, str(bit), pair[1-bit]) not in trace["C"]:
                raise ValueError("tap sample differs from controller input")
        observed.append(int(pair, 2))
        if len(observed) == 2:
            break
    return (observed + [None, None])[:2]


def witness(logs, tag, info, failure, first, clocks, period):
    index, bit, observed, expected, edge, time = failure
    index, bit, edge, time = map(int, (index, bit, edge, time))
    inst = info["captures"][bit]
    if edge != index + 2 or time != first + edge * 1000 * period + clocks[inst]:
        raise ValueError("wrong capture edge for the failed launch")
    stimulus = logs / f"{tag}_stimulus.log"
    lines = stimulus.read_text().splitlines()
    vectors = gate_trial.custom.saved(logs, info) if "custom" in info else None
    _, answers = pins.stimulus(stimulus, info["top"], len(lines), period * 1000, vectors)
    value = (answers[index] >> bit) & 1
    if expected != str(value) or observed == expected:
        raise ValueError("wrong reference result in simulator log")
    q = ["x"] * len(info["captures"])
    for t, b, level in events(logs / f"{tag}_q.log")["Q"]:
        if t <= time + 900 * period:
            q[int(b)] = level
    if q[bit] != observed:
        raise ValueError("reported Q differs from trace")
    digits = (len(q) + 3) // 4
    observed_word = None
    if set(q) <= {"0", "1"}:
        observed_word = f"0x{int(''.join(reversed(q)), 2):0{digits}x}"
    trace = events(logs / f"{tag}_bit{bit}_events.log")
    if (time, str(index), expected) not in trace["C"]:
        raise ValueError("receiver log lacks failing capture")
    changes = [(t, level) for t, level in trace["D"] if t < time]
    d_time, d = changes[-1] if changes else (None, "x")
    if d != observed:
        raise ValueError("receiver D and sampled Q disagree")
    return dict(index=index, bit=bit, pin=inst + "/Q", expected=value,
                observed=int(observed) if observed.isdecimal() else observed, capture_fs=time,
                input="0x" + lines[index].split()[3], expected_word=f"0x{answers[index]:0{digits}x}",
                observed_word=observed_word, previous_d_fs=d_time, d=d)


def rows(data, tag, captures):
    values = {r["name"]: r for r in corner(data, tag)["endpoints"]}
    if set(values) != {f"{p}/D:{edge}" for p in captures for edge in ("rise", "fall")}:
        raise ValueError(f"{tag} incomplete receiver bank")
    return values


def check_case(trial, logs, name, tag, info, monitor, timing, sensor, result):
    base = f"../gate/{name}/"
    vcs.check_annotation((logs / f"compile_{tag}.log").read_text(),
                         {base + tag + ".sdf": "gate_tb.dut",
                          base + "sensor_" + tag + ".sdf": "gate_tb.sensor"})
    result["annotation"] = info["annotation"][tag]
    coverage = result["sensor_annotation"] = monitor["annotation"][tag]
    require(trial / f"sensor_{tag}.sdf", coverage["sdf_sha256"])
    if (coverage["flops"], coverage["cell_arcs"], coverage["wires"]) != (3, 32, 35):
        raise ValueError("incomplete sensor annotation")
    tap_clocks = pins.clock_insertions((trial / f"sensor_{tag}.sdf").read_text(),
                                      monitor["launches"] + monitor["captures"])
    clocks = pins.load_clocks(trial, logs, tag, info)
    table = settings(info["retune"])
    trace = events(logs / f"{tag}_calibration.log")
    sim = (logs / f"{tag}.log").read_text()
    rise, fall = sample(trace, tap_clocks)
    result.update(rise=rise, fall=fall, clk_code=None, period_ps=None, checked=0, restart_words=0)
    if "Calibration fault" in sim:
        if (rise != 0 or fall is not None or trace["REQUEST"] or trace["CLK"]
                or trace["RUN"] or trace["LOCK"]):
            raise ValueError("unexpected calibration fault after clock request")
        launch = next(i for i, (_, level) in enumerate(trace["L"]) if level == "1")
        if trace["R"][launch + 6][2] == "11":
            raise ValueError("rising probe settled before the controller fault")
        result.update(outcome="fault", passed=False, errors=["Calibration fault"])
        return
    request, code, period = map(int, trace["REQUEST"][0])
    if (rise ^ fall != 3 or {3: 1, 1: 2, 0: 3}[rise] != code
            or prepare.validate_table(table)[code] != period):
        raise ValueError("request disagrees with taps or preset")
    result.update(clk_code=code, period_ps=period)
    failure = re.findall(r"^Launch (\d+) output (\d+) Q=([01xz]) expected=([01]) "
                         r"on edge (\d+) at (\d+) fs$", sim, re.M)
    if failure:
        first = trace["CLK"][0][0]
        (lock,), = trace["LOCK"]
        (run,), = trace["RUN"]
        if not (request < lock < run < first and lock - request == 40137000):
            raise ValueError("unexpected startup handshake")
        for n, (time, state, enabled) in enumerate(trace["CLK"]):
            if (time, state, enabled) != (first + 500 * period * n, str(1 - n % 2), "1"):
                raise ValueError("wrong clock before arithmetic failure")
        bad = witness(logs, tag, info, failure[0], first, clocks, period)
        checked = bad["index"] - (8 if info.get("after_startup") else 0)
        result.update(outcome="wrong_q", first_bad_launch=bad, checked=checked, passed=False,
                      errors=["wrong receiver Q"])
        return
    if info.get("after_startup"):
        raise ValueError("a partial diagnostic cannot certify a complete stream")
    marker = (rf"^PASS gate_tb period_ps={period} expect_cycles=2 "
              r"checked=10000 other_epoch_mismatches=([1-9]\d*)$")
    mismatch, = re.findall(marker, sim, re.M)
    result.update(checked=10000, restart_words=4, other_epoch_mismatches=int(mismatch))
    cal = result["calibration"] = clock_trace(trace, table, info["words"])
    try:
        cal["samples"], result["sensor_pins"] = sensor_trace(
            trace, tap_clocks, rows(sensor, tag, monitor["captures"]), 20, cal, table)
    except ValueError as error:
        if "D changed to" not in str(error):
            raise
        pins.record_error(result, "sensor: " + str(error))
    pins.check_case(logs, tag, period, 2, info, rows(timing, tag, info["captures"]),
                    20, clocks, result, cal["first_source_fs"])
    result["outcome"] = "pass" if result["passed"] else "pin_violation"


def check(trial, logs):
    info = read(trial / "manifest.json")
    cases = read(trial / "pvt_cases.json")
    name = inputs(trial, logs, info)
    monitor = read(trial / "sensor_manifest.json")
    timing = read(trial / "timing.json")
    sensor = read(trial / "sensor_timing.json")
    pins.validate(timing)
    pins.validate(sensor)
    tile = read(HERE.parent / "datapath/tile_cm3100.json")["corners"]
    taps = read(HERE.parent / "taps/results.json")
    base = read(ARCHIVE / "manifest.json")
    require(trial / "routed.v", base["sha256"]["routed.v"])
    require(trial / "sensor.v", taps["sha256"]["routed.v"])
    _, interface = gate_trial.checked_interface(trial, info)
    if (any(info[key] != value or base[key] != value for key, value in interface.items())
            or not cases or cases != [c["name"] for c in timing["corners"]]
            or set(cases) != info["annotation"].keys()):
        raise ValueError("unexpected arithmetic interface or case list")
    for tag in cases:
        tap = taps["corners"][tag]
        lib = f"sky130_fd_sc_hd__{tag}.lib"
        one = dict(uncertainty_ps=20, corners=[corner(timing, tag)])
        timing_hash = sha256((json.dumps(one, indent=2) + "\n").encode()).hexdigest()
        if (tile[tag]["timing_sha256"] != timing_hash
                or tap["endpoints"] != corner(sensor, tag)["endpoints"]
                or not (tile[tag]["lib_sha256"] == tap["lib_sha256"]
                        == info["source_sha256"][lib] == monitor["source_sha256"][lib])
                or tile[tag]["sdf_sha256"] != info["annotation"][tag]["sdf_sha256"]
                or tap["sdf_sha256"] != monitor["annotation"][tag]["sdf_sha256"]):
            raise ValueError(f"{tag} differs from characterized delays")
    require(trial / "table.json", digest(ARCHIVE / "table.json"))
    require(trial / "controller.sv", digest(prepare.CONTROLLER))
    if (trial / "gate_tb.sv").read_text() != bench(name, info, cases):
        raise ValueError("bench differs from controller and preset configuration")
    reports = {}
    for tag in cases:
        result = reports[tag] = dict(passed=True, first_bad_launch=None, pins={})
        try:
            check_case(trial, logs, name, tag, info, monitor, timing, sensor, result)
        except (OSError, KeyError, IndexError, ValueError, TypeError) as error:
            pins.record_error(result, str(error))
            result["outcome"] = "invalid"
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    if read(args.trial / "manifest.json").get("controller") == "pvt_closedloop":
        from pvt.closedloop import check as alternate
        return alternate.main(args.trial, args.logs)
    reports = check(args.trial, args.logs)
    dump(args.logs / "pin_checks.json", reports)
    for tag, r in reports.items():
        detail = r["first_bad_launch"] or r.get("errors", [""])[0]
        print(f"{tag} {r['outcome']} code={r.get('clk_code')} period_ps={r.get('period_ps')} {detail}")
    return int(any(not r["passed"] for r in reports.values()))


if __name__ == "__main__":
    sys.exit(main())
