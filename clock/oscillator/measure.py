"""Measure every clock crossing and verify the stored selector during each run."""

import argparse
from bisect import bisect_left
import json
import re
from tempfile import TemporaryDirectory
from pathlib import Path

import source as circuit
from source import BUILD, VECTORS, hd, edges, read_raw


def crossing_times(t, values, vdd, fraction):
    observed = edges(t, values, vdd*fraction)
    return [[round(r*1000), round(f*1000)]
            for r, f in zip(observed["rise_ps"], observed["fall_ps"], strict=True)]


def pulses(t, values, vdd, lower=0.1):
    """Require each 50% crossing to reach both voltage thresholds exactly once."""
    if max(values[0], values[-1]) >= 0.1*vdd:
        raise ValueError("clock or control starts or ends active")
    pairs = crossing_times(t, values, vdd, 0.5)
    slowest = [0, 0]
    for (a, f), (b, e), (c, d) in zip(crossing_times(t, values, vdd, lower), pairs,
                                        crossing_times(t, values, vdd, 1-lower), strict=True):
        if not a < b < c < d < e < f:
            raise ValueError("out-of-order crossings")
        slowest = [max(slowest[0], c-a), max(slowest[1], f-d)]
    return pairs, slowest


def readback(t, traces, vdd, stamp, end, code):
    a, b = bisect_left(t, stamp/1000), bisect_left(t, end/1000)
    if b <= a:
        raise ValueError("empty readback interval")
    values = {}
    for node in ("q0", "q1", "sel1", "sel2", "sel3"):
        samples = traces[node][a:b]
        if min(samples) >= 0.9*vdd:
            values[node] = 1
        elif max(samples) <= 0.1*vdd:
            values[node] = 0
        else:
            raise ValueError(f"{node} unstable while running")
    if values["q0"] + 2*values["q1"] != code or any(
            values[f"sel{i}"] != int(i == code) for i in (1, 2, 3)):
        raise ValueError(f"wrong code {values} for request {code}")
    return values


def check_raw(dest, spec):
    # Regenerate the netlist and PDK cards separately so that an earlier
    # circuit, different stimulus or stale corner cannot reuse this trace.
    with TemporaryDirectory(dir=BUILD) as tmp:
        text, stop = circuit.deck(Path(tmp), spec)
        if (dest/"run.sp").read_text() != text:
            raise ValueError(f"{dest} deck differs from source")
        for name in ("models.spice", "hd.spice"):
            if hd.digest(Path(tmp)/name) != hd.digest(dest/name):
                raise ValueError(f"{dest} model mismatch in {name}")
    log = (dest/"run.log").read_text().lower()
    if any(word in log for word in ("error", "warning", "aborted", "timestep too small")):
        raise ValueError(f"check {dest}/run.log")
    version, = re.findall(r"^(ngspice-[0-9.]+) done$", log, re.M)
    shifts = [float(line.split()[-1]) for line in log.splitlines() if "[delvto]" in line]
    if shifts != [spec["shift_mv"]/1000]*(40 if spec["shift_mv"] else 0):
        raise ValueError("threshold shift readback mismatch")
    return version, stop


def measure(tag, case):
    dest = BUILD / f"{tag}_{case}"
    spec = circuit.experiment(tag, case)
    version, stop = check_raw(dest, spec)
    t, traces = read_raw(dest/"trace.raw", stop)
    if set(traces) != set(VECTORS):
        raise ValueError("unexpected trace inventory")
    vdd = spec["supply_v"]
    seen, slew, lib_slew = {}, {}, {}
    for node in ("enable", "gate", "raw", "gated"):
        seen[node], slew[node] = pulses(t, traces[node], vdd)
        _, lib_slew[node] = pulses(t, traces[node], vdd, 0.2)
    write = edges(t, traces["write"], vdd/2)
    writes = [round(x*1000) for x in write["fall_ps"]]
    reopen = [round(x*1000) for x in write["rise_ps"]] + [stop*1000]
    windows, assigned = [], {"raw": 0, "gated": 0}
    for code, enable, gate, stored, close in zip(spec["codes"], seen["enable"], seen["gate"],
                                                writes, reopen, strict=True):
        state = readback(t, traces, vdd, *enable, code)
        burst = dict(corner=tag, code=code, readback=state, write_close_fs=stored,
                     enable_fs=[enable], gate_fs=[gate])
        for node in assigned:
            train = [[r, f] for r, f in seen[node] if enable[0] < r < f < close]
            assigned[node] += len(train)
            burst[node+"_fs"] = train
        windows.append(burst)
    if any(assigned[node] != len(seen[node]) for node in assigned):
        raise ValueError("pulse outside an active or stopping burst")
    files = ("run.sp", "models.spice", "hd.spice", "trace.raw", "run.log")
    record = dict(spec=spec, simulator=version, samples=len(t), stop_fs=stop*1000,
                  max_10_90_slew_fs=slew, max_20_80_slew_fs=lib_slew,
                  sha256={f: hd.digest(dest/f) for f in files})
    if len(windows) == 1:
        record.update(windows[0])
    else:
        record["bursts"] = windows
    return record


def save(path, result):
    path.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", choices=circuit.CODES)
    parser.add_argument("case", default="nominal", nargs="?")
    args = parser.parse_args()
    out = measure(args.tag, args.case)
    name = args.tag if args.case == "nominal" else f"{args.tag}_{args.case}"
    save(BUILD / f"{name}.json", out)
    print(BUILD / f"{name}.json")
