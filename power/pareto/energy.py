"""Compare equal-rate TT activity across two fixed-depth tile gate regressions."""

import argparse
from functools import lru_cache
import math
import os
from pathlib import Path
import shutil
import sys

from eligible import HERE, ROOT, candidates, intervals, sweep

sys.path[:0] = [str(HERE.parent), str(ROOT / "pareto/gate")]
from estimate import (BASELINE, CORNERS, analyze_power, check_receiver, digest, dump, inventory,
                      load_top, pins, read, read_activity, solve, verify_file)
from recount import verify_reports
from tile import SEED, _words, golden, reference
from check_depth import check
from preflight import require

TT = CORNERS["tt"]
CYCLES = 9994


@lru_cache
def changes(column, offset):
    data = _words("tiledcompact_wave", 64, 10000, int(SEED, 16))
    if column == "result":
        data = [reference("tiledcompact_wave", v) for v in data]
    edges = [a ^ b for a, b in zip(data[offset:offset+CYCLES], data[offset+1:])]
    return [sum((value >> bit) & 1 for value in edges)
            for bit in range(40 if column == "result" else 64)]


def validate(out, point):
    name, k, period = point["design"], point["latency"], point["period_ps"]
    row, = [r for r in candidates() if r["design"] == name]
    require(k == row["k"] and any(lo <= period and (hi is None or period <= hi)
                                 for lo, hi in intervals(row)), "outside the fixed-phase TT window")
    layout = read(sweep.HERE / "inputs.json")[name]
    need = sweep.requirements(layout["corners"]["tt"], 0)
    _, margins = sweep.phase(need, k if row["family"] == "wave" else 1, False, period)
    stress, = [r for r in sweep.rows_for(name, layout, "tt", 50000)
               if r["k"] == k and r["grid_ps"] == 1 and r["phase_mode"] == "fixed"]
    stress_slack = None
    if any(lo <= period and (hi is None or period <= hi) for lo, hi in intervals(stress)):
        _, reserves = sweep.phase(sweep.requirements(layout["corners"]["tt"], 50000),
                                  k if row["family"] == "wave" else 1, False, period)
        stress_slack = min(reserves.values())
    require(all(layout["sha256"][f] == point["sha256"][f] for f in
                ("routed.v", "mapped.v", "timing.json", "tt.sdf", f"sky130_fd_sc_hd__{TT}.lib"))
            and layout["corners"]["tt"]["raw_sdf_sha256"] == point["sha256"]["raw.sdf"],
            "gate export differs from the timed layout")
    require(point["vcs"] == BASELINE and point["seed"] == SEED and point["words"] == 10000
            and point["sha256"]["power_q.log"] == golden()[1], "wrong gate stream")
    traffic = dict(results=CYCLES, period_ps=period, corner=TT)
    measured = verify_reports(out, traffic, point)
    clocks = [n for n in measured if n.endswith("/CLK")]
    require(len(clocks) == layout["flops"] and all(measured[n][0] == 2*CYCLES for n in clocks)
            and layout["delay_cells"] == point["delay_cells"], "wrong clock or delay inventory")
    for bank, column, offset in (("inputs", "data", k + 1), ("launches", "data", k),
                                 ("captures", "result", 0)):
        actual = [measured[pin][0] for pin in point[bank]]
        require(actual == changes(column, offset), f"{bank} activity differs from expected words")
    watts = {row[-1]: float(row[3]) for row in (line.split() for line in
             (out / "instances.rpt").read_text().splitlines()[3:])}
    mid = {}
    for i, bank in enumerate(point["banks"], 1):
        cells = [v for n, v in watts.items() if n.startswith(f"m{i}_")]
        require(i == bank["stage"] and len(cells) == bank["flops"]
                and bank["captures"] == 10000 * len(cells), "wrong intermediate register count")
        mid[f"m{i}"] = period * math.fsum(cells)
    count = sum(bank["flops"] for bank in point["banks"])
    require(count == len(clocks) - 104, "wrong total midpoint count")
    return dict(design=name, k=k, period_ps=period, latency_ps=k*period, slack_fs=margins,
                stress_slack_fs=stress_slack, pJ=point["pj_per_result"],
                receiver_d_changes=sum(measured[n[:-1] + "D"][0] for n in point["captures"]),
                result_q_changes=sum(measured[n][0] for n in point["captures"]),
                clock_pJ=period*point["clock_w"], clock_load_fF=point["clock_buffer_load_ff"],
                delays_pJ=period*point["delay_cells_w"], delay_cells=point["delay_cells"],
                midpoint_pJ=sum(mid.values()), midpoint_flops=count, banks_pJ=mid,
                sequential_pJ=period*point["sequential_w"], combinational_pJ=period*point["combinational_w"])


def measure(logs, out):
    [bench] = [ROOT / line.split()[1] for line in (logs / "inputs.sha256").read_text().splitlines()
               if line.endswith("/gate_tb.sv")]
    folder = bench.parent
    info = read(folder / "manifest.json")
    (tag, period, k), = read(folder / "cases.json")
    key = f"{tag}_{period}"
    summary = (logs / "summary.log").read_text().splitlines()
    require(tag == "tt" and info["depth"]["power"] and f"VCS {BASELINE}  top gate_tb" in summary
            and "Regression exit code 0" in summary
            and summary[-1] == "Log transfer exit code 0, validation exit code 0", "need a passing CAE run")
    checks = check(folder, logs)
    report = checks[key]
    require(report["passed"] and checks == read(logs / "pin_checks.json"), "failed gate checks")
    route = ROOT / info["route"]
    timing, meta = load_top("tiledcompact", info["top"].rsplit("_", 1)[1], True, route.parents[1])
    require(meta["sha256"] == info["source_sha256"], "changed routed inputs")
    timing["corners"] = [c for c in timing["corners"] if c["name"] == TT]
    raw = solve(timing, 1 if info["middles"] else k, period_ps=period)
    require(raw["feasible"], "outside routed period window")
    lib = Path(os.environ["SKY130HD"]).resolve() / f"sky130_fd_sc_hd__{TT}.lib"
    verify_file(lib, meta["sha256"])
    cells = inventory((route / "routed.v").read_text())
    first = report["pins"][info["captures"][0] + "/D"]["first_capture_fs"]
    observed = read_activity(logs / "power.log", pins(cells, info), first, period, CYCLES)
    start = first + 950 * period + 1
    for i, inst in enumerate(info["captures"]):
        check_receiver(logs / f"{key}_bit{i}_events.log", observed[inst + "/D"],
                       start, start + CYCLES * period * 1000)
    point = analyze_power(out, route, lib, info, cells, observed, CYCLES, period, 1.8)
    shutil.copyfile(logs / "power.log", out / "activity.txt")
    hashes = {f: digest(logs / f) for f in ("power.log", "power_q.log", "pin_checks.json")}
    hashes.update({f: digest(out / f) for f in ("power.rpt", "instances.rpt", "caps.tsv")})
    hashes.update(meta["sha256"])
    hashes["tt.sdf"] = info["annotation"]["tt"]["sdf_sha256"]
    hashes["raw.sdf"] = info["annotation"]["tt"]["raw_sdf_sha256"]
    point.update(design=info["depth"]["trial"], latency=k, period_ps=period, sha256=hashes,
                 seed=info["seed"], words=info["words"], vcs=BASELINE,
                 pulse_min_ps=meta["corners"][TT]["pulse"]["min_period_ps"],
                 timing_slack_ps={key: r["slack_ps"] for key, r in raw["checks"].items()},
                 banks=report["midpoints"],
                 inputs=[cells[n][1]["D"] for n in info["launches"]],
                 launches=[n + "/Q" for n in info["launches"]],
                 captures=[n + "/Q" for n in info["captures"]])
    dump(out / "point.json", point)


def compare(folder):
    rows = {}
    for kind in ("registered", "wave"):
        out = folder / kind
        data = read(out / "point.json")
        rows[kind] = validate(out, data)
        require(bool(data["banks"]) == (kind == "registered"), "wrong circuit family")
    a, b = rows["registered"], rows["wave"]
    require(a["period_ps"] == b["period_ps"], "different tile rates")
    rows["energy_change_pct"] = 100 * (b["pJ"] / a["pJ"] - 1)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measure", type=Path, nargs=2, metavar=("PIPE_LOG", "WAVE_LOG"))
    parser.add_argument("--folder", type=Path)
    args = parser.parse_args()
    try:
        if args.measure:
            folder = args.folder or ROOT / "build/power/pareto"
            for logs, kind in zip(args.measure, ("registered", "wave")):
                measure(logs, folder / kind)
            rows = compare(folder)
            dump(folder / "summary.json", rows)
        else:
            folder = args.folder or HERE / "results"
            rows = compare(folder)
            require(rows == read(folder / "summary.json"), "energy comparison changed")
        for role in ("registered", "wave"):
            row = rows[role]
            print(f"{row['design']} K={row['k']} {row['period_ps']} ps {row['pJ']:.5f} pJ/tile")
    except (KeyError, OSError, ValueError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
