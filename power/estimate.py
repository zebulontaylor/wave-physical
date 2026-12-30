#!/usr/bin/env python3
"""Compare two gate regressions at one checked result per period."""

import argparse
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "gate"))
from activity import pins
from recount import VOLTAGES, power_summary
from check import check, read
from compare import load_top, solve, verify_file
from trial import inventory
from screen import check_annotation, digest, dump, run
from vcs import BASELINE

CORNERS = {corner[:2]: corner for corner in VOLTAGES}


def read_activity(path, names, first_fs, period, cycles):
    header, *lines = path.read_text().splitlines()
    duration = cycles * period * 1000
    start = first_fs + 950 * period + 1
    if header.split() != ["window_fs", str(start), str(start + duration)]:
        raise ValueError(f"{path}: wrong steady-state window")
    measured = {}
    for line in lines:
        name, count, high = line.split()
        count, high = int(count), int(high)
        if name in measured or count < 0 or not 0 <= high <= duration:
            raise ValueError(f"invalid activity on {name}")
        if name.startswith(("clk", "wp_launch_delay_")) or name.endswith("/CLK"):
            if count != 2 * cycles or not 0 < high < duration:
                raise ValueError(f"missing clock edges on {name}")
        measured[name] = count, high / duration
    if measured.keys() != set(names) or measured["clk"][1] != 0.5:
        raise ValueError("incomplete activity or wrong clock duty")
    return measured


def verify_toggles(measured, words, info, cells):
    # First local capture corresponds to result 0. At the start of the
    # window the launch bank holds word 2 and the inputs already show word 3.
    def verify(name, column, offset, bit):
        count = sum(((words[i][column] ^ words[i - 1][column]) >> bit) & 1
                    for i in range(offset + 1, len(words) - 3 + offset))
        if measured[name][0] != count:
            raise ValueError(f"{name}: measured {measured[name][0]} changes, expected {count}")

    for bit, inst in enumerate(info["launches"]):
        verify(cells[inst][1]["D"], 0, 3, bit)
        verify(inst + "/Q", 0, 2, bit)
    for bit, inst in enumerate(info["captures"]):
        verify(inst + "/Q", 1, 0, bit)


def check_receiver(path, measured, start, stop):
    """Integrate the separate receiver trace including glitches between captures."""
    last, value, changes, high = start, None, 0, 0
    for line in path.read_text().splitlines():
        if not line.startswith("D "):
            continue
        _, time, level = line.split()
        t = int(time)
        if t >= stop:
            break
        if t >= start:
            if value not in ("0", "1"):
                raise ValueError(f"{path}: unknown receiver state")
            high += int(value) * (t - last)
            changes += 1
            last = t
        value = level
    if value not in ("0", "1"):
        raise ValueError(f"{path}: unknown receiver state")
    high += int(value) * (stop - last)
    if measured != (changes, high / (stop - start)):
        raise ValueError(f"{path}: receiver trace disagrees with activity counters")


def analyze_power(out, route, lib, info, cells, measured, cycles, period, voltage):
    out.mkdir(parents=True, exist_ok=True)
    with (out / "activity.tcl").open("w") as fp:
        for name, (count, duty) in measured.items():
            if name == "clk":
                continue
            flag = "-pins" if "/" in name else "-input_ports"
            print(f"set_power_activity {flag} {{{name}}} -activity {count/cycles} -duty {duty}", file=fp)
    run(["sta", "-no_init", "-exit", str(HERE / "report.tcl")], out, "sta.log",
        LIB=str(lib), NETLIST=str(route / "routed.v"), TOP=info["top"],
        PERIOD_PS=str(period), PARASITICS=str(route / "routed.spef"))
    sta = (out / "sta.log").read_text()
    if "Warning:" in sta:
        raise ValueError(f"inspect {out / 'sta.log'}")
    check_annotation(out / "parasitics.rpt")
    annotated, missing = (out / "coverage.rpt").read_text().split("Unannotated pins:")
    expected = {"clk"} | {cells[c][1]["Q"] for c in info["captures"]}
    if (set(re.findall(r"^\s*user (\S+)", annotated, re.M)) != measured.keys() - {"clk"}
            or set(missing.split()) != expected):
        raise ValueError(f"incomplete pin annotation in {out}")

    return dict(opensta=sta.splitlines()[0], **power_summary(out, measured, cycles, period, voltage))


def estimate(logs, out, libdir, variant):
    info = read(logs / "manifest.json")
    (tag, period, latency), = read(logs / "cases.json")
    case = f"{tag}_{period}"
    corner = CORNERS[tag]
    lib = libdir / f"sky130_fd_sc_hd__{corner}.lib"
    summary = (logs / "summary.log").read_text().splitlines()
    if (latency != 2 or info["words"] != 10000 or
            f"VCS {BASELINE}  top gate_tb" not in summary or "Regression exit code 0" not in summary or
            summary[-1] != "Log transfer exit code 0, validation exit code 0" or
            not all((logs / file).is_file() for file in ("inputs.sha256", "checks.sha256"))):
        raise ValueError(f"{logs}: expected one successful gate regression at latency two")
    checks = check(logs, logs)
    if not checks[case]["passed"] or checks != read(logs / "pin_checks.json"):
        raise ValueError(f"{logs}: gate trace validation failed")

    route = ROOT / info["route"]
    design, suffix = info["top"].rsplit("_", 1)
    timing, meta = load_top(design, variant, True, route.parents[1])
    if (suffix != variant or meta["sha256"] != info["source_sha256"] or
            any(info["sha256"][k] != meta["sha256"][k] for k in ("timing.json", "routed.v"))):
        raise ValueError("routed inputs do not match staged sources")
    verify_file(lib, meta["sha256"])
    timing["corners"] = [c for c in timing["corners"] if c["name"] == corner]
    result = solve(timing, 1 if variant == "pipe" else 2, period_ps=period)
    pulse = meta["corners"][corner]["pulse"]["min_period_ps"]
    if not result["feasible"] or period < pulse:
        raise ValueError(f"{info['top']}: outside {tag} timing or pulse bounds")

    cells = inventory((route / "routed.v").read_text())
    cycles = info["words"] - 4
    first = checks[case]["pins"][info["captures"][0] + "/D"]["first_capture_fs"]
    measured = read_activity(logs / "power.log", pins(cells, info), first, period, cycles)
    start = first + 950 * period + 1
    for bit, inst in enumerate(info["captures"]):
        check_receiver(logs / f"{case}_bit{bit}_events.log", measured[inst + "/D"],
                       start, start + cycles * period * 1000)
    stimulus = (logs / f"{case}_stimulus.log").read_text().splitlines()
    words = [tuple(int(x, 16) for x in line.split()[3:]) for line in stimulus]
    verify_toggles(measured, words, info, cells)
    observed = logs / "power_q.log"
    if observed.exists() or info["top"].startswith("tiledcompact_"):
        samples = [line.split() for line in observed.read_text().splitlines()]
        if len(samples) != len(words) or any(
                len(row) != 2 or row[0] != str(i) or int(row[1], 16) != words[i][1]
                for i, row in enumerate(samples)):
            raise ValueError("sampled receiver Q sequence differs from the reference")
    values = analyze_power(out, route, lib, info, cells, measured, cycles, period, VOLTAGES[corner])
    shutil.copyfile(logs / "power.log", out / "activity.txt")
    values["receiver_d_transitions"] = sum(measured[inst + "/D"][0] for inst in info["captures"])
    values["result_q_transitions"] = sum(measured[inst + "/Q"][0] for inst in info["captures"])
    traffic = dict(corner=corner, period_ps=period, latency=latency, checked=info["words"], results=cycles,
                   seed=info["seed"], vcs=BASELINE, uncertainty_ps=timing["uncertainty_ps"],
                   words_sha256=sha256(str(words).encode()).hexdigest())
    hashes = {k: digest(logs / k) for k in ("manifest.json", "power.log", "pin_checks.json")}
    if observed.exists():
        hashes["power_q.log"] = digest(observed)
    hashes.update({k: digest(out / k) for k in ("instances.rpt", "caps.tsv", "power.rpt")})
    values.update(top=info["top"], route=info["route"], logs=os.path.relpath(logs, ROOT),
                  sha256={**hashes, **meta["sha256"]}, pulse_min_ps=pulse,
                  timing_slack_ps={k: v["slack_ps"] for k, v in result["checks"].items()})
    return traffic, values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pipe", type=Path, help="CAE log directory of the registered reference")
    parser.add_argument("wave", type=Path, help="CAE log directory of the wave variant")
    args = parser.parse_args()
    if not os.getenv("SKY130HD"):
        parser.error("set SKY130HD to the SKY130 HD Liberty directory")
    libdir = Path(os.environ["SKY130HD"]).resolve()
    out = ROOT / "build/power" / (args.pipe.name + "_" + args.wave.name)
    try:
        traffic, pipe = estimate(args.pipe, out / "pipe", libdir, "pipe")
        other, wave = estimate(args.wave, out / "wave", libdir, "wave")
        if traffic != other:
            raise ValueError("different operands, results, period or test conditions")
        delta = 100 * (wave["pj_per_result"] / pipe["pj_per_result"] - 1)
        dump(out / "energy.json", dict(traffic=traffic, pipe=pipe, wave=wave, wave_change_pct=delta))
        print(f"{pipe['pj_per_result']:.5f} -> {wave['pj_per_result']:.5f} pJ/result ({delta:+.2f}%)")
        print(out / "energy.json")
    except (ValueError, KeyError, OSError, IndexError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
