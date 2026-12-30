"""Reconcile the staged FEC vectors, receiver timing and local clock edges."""

import argparse
from pathlib import Path

from prepare import depths, END, WORDS, activity, read, require, screen, trial, vectors, window_start
from gate import check as pins
from check_depth import intermediates


def counters(path, names, period, first_index):
    first, *lines = path.read_text().splitlines()
    start = pins.FIRST_SOURCE_FS + first_index * period * 1000 - 1
    dt = (END-first_index) * period * 1000
    require(first.split() == ["window_fs", str(start), str(start + dt)], "wrong activity window")
    values = {}
    for line in lines:
        pin, count, high = line.split()
        count, high = int(count), int(high)
        require(pin not in values and count >= 0 and 0 <= high <= dt, "bad activity")
        if pin == "clk" or pin.endswith("/CLK"):
            require(count == 2*(END-first_index) and 0 < high < dt, "clock missing an edge")
        values[pin] = (count, high/dt)
    require(values.keys() == set(names) and values["clk"][1] == .5, "activity coverage")
    return values


def check(folder, logs):
    info = read(folder/"manifest.json")
    timing = read(folder/"timing.json")
    cases = pins.gate_cases(folder/"cases.json",max_latency=4)
    widths = info["depth"]["stage_widths"]
    names = info["launches"] + info["middles"] + info["captures"]
    require(len(names) == len(set(names)) == sum(widths), "wrong register count")
    excluded = set(info.get("excluded",{}))
    require(excluded <= {"ff"} and {q[0] for q in cases} == {"tt","ff","ss"} - excluded, "missing corner")
    for tag in excluded:
        raw = folder/tag/"raw.sdf"
        require(screen.digest(raw) == info["excluded"][tag]["raw_sha256"],"changed excluded corner")
    for path, expected in info["sha256"].items():
        require(screen.digest(folder/path) == expected, "stale " + path)
    hashes = {f:screen.digest(folder/f) for f in ("manifest.json","timing.json","cases.json","vectors.hex")}
    pins.check_hashes(logs, info, hashes, cases)
    expected = vectors(widths[0],info["top"])
    packed = [int(line,16) for line in (folder/"vectors.hex").read_text().splitlines()]
    require(packed == [(answer << widths[0]) | word for word, answer in expected], "wrong staged vectors")
    cells = trial.inventory((folder/"routed.v").read_text())
    require(depths(info,cells,len(widths)-1) == info["depth"],"stage alignment changed")
    report = {}
    for tag, t, k in cases:
        require(t == info["tradeoff"][tag]["period_ps"] and k == len(widths)-1, "wrong schedule")
        key = f"{tag}_{t}"
        pins.check_annotation(logs, tag, info["annotation"][tag], len(names))
        sdf = folder/(tag+".sdf")
        require(screen.digest(sdf) == info["annotation"][tag]["sdf_sha256"], "different SDF")
        clocks = pins.clock_insertions(sdf.read_text(), names)
        corner, = [v for v in timing["corners"] if v["name"].startswith(tag+"_")]
        rows = {r["name"]:r for r in corner["endpoints"]}
        result = dict(pins={}, passed=True, first_bad_launch=None)
        pins.check_case(logs, key, t, k, info, rows, timing["uncertainty_ps"], clocks, result, vectors=expected)
        require(result["passed"] and len(result["pins"]) == widths[-1], f"receiver error: {result}")
        lines = (logs/(key+".log")).read_text().splitlines()
        result["middle"] = intermediates(lines, info, clocks, rows, timing["uncertainty_ps"], t*1000)
        values = (logs/(key+"_power_q.log")).read_text().splitlines()
        require(len(values) == WORDS and all(line.split()[0] == str(i)
                and int(line.split()[1],16) == expected[i][1] for i,line in enumerate(values)),
                "Q values differ")
        power = logs/(key+"_power.log")
        counters(power, activity.pins(cells, info), t, window_start(info))
        result.update(activity_sha256=screen.digest(power), log_sha256=screen.digest(logs/(key+".log")),
                      checked=WORDS, period_ps=t, depth=k)
        report[tag] = result
        print(tag, WORDS, "correct words at", t, "ps")
    screen.dump(logs/"fec_checks.json", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder",type=Path)
    p.add_argument("logs",type=Path)
    options = p.parse_args()
    check(options.folder,options.logs)
