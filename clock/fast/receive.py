"""Check one-cycle readout of routed Hamming data and bridge flags."""

import argparse
import json
import math
import os
from pathlib import Path

from fast import HERE, TOP, report

HD = "small_hd_wave"


def margins(block, corner, point, percent):
    """Subtract the adverse clock phase separately for setup and hold."""
    bridge = block["corners"][corner][percent]
    sink = point["output"][percent]
    period, half = point["short_ps"], point["short_half_ps"]
    values = dict(bridge_setup=period - bridge["data_floor_ps"],
                  bridge_hold=bridge["hold_slack_ps"],
                  bridge_width=half - math.ceil(bridge["pulse_floor_ps"] / 2),
                  receiver_width=half - math.ceil(sink["pulse_floor_ps"] / 2))
    for group in ("data", "flags"):
        values[group + "_setup"] = period + sink["early_ps"] - sink[group]["data_floor_ps"]
        values[group + "_hold"] = sink[group]["hold_slack_ps"] - sink["late_ps"]
    return values


def measure(work, source, top, clock, lib, percent, pins):
    folder = work / top
    folder.mkdir(parents=True, exist_ok=True)
    local = work / "local.tsv"
    (folder / "sink.rpt").unlink(missing_ok=True)
    report.run(["sta", "-no_init", "-exit", str(HERE / "output.tcl")], folder, "sta.log",
               TOP=top, CLK=clock, LIB=str(lib), PERCENT=str(percent), NETLIST=str(source / "routed.v"),
               SPEF=str(source / "routed.spef"), SINK=str(HERE / "sink.v"), LOCAL=str(local))
    if "Warning:" in (folder / "sta.log").read_text() or (folder / "limits.rpt").stat().st_size:
        raise ValueError(f"inspect STA or electrical warnings in {folder}")
    report.check_annotation(folder / "parasitics.rpt")
    checks = report.summarize(folder / "sink.tsv", {"reg": pins, "out": set()})
    return {k: checks[k] for k in ("data_floor_ps", "hold_slack_ps")}


def screen(work, hd, bridge, lib, percent):
    data = measure(work, hd, HD, "clk", lib, percent, {f"result[{i}]" for i in range(8)})
    flags = measure(work, bridge, TOP, "tile_clk", lib, percent, {"launch_enable", "read_valid"})
    early, late, rise, fall = (float(v) * 1000 for v in (work / "local.tsv").read_text().split())
    # Model another leaf with the same local phase, slews, pulse widths
    # and flop type as result[0]. It need not drive any extra clock load.
    lines = (work / HD / "local_pulse.rpt").read_text().splitlines()
    pin = "_32_/CLK"
    pulse = work / "leaf.rpt"
    pulse.write_text("\n".join(lines[:3] + [line for line in lines if line.startswith(pin + " ")]) + "\n")
    width = report.check_pulses(pulse, {pin}, report.UNCERTAINTY, derated=bool(percent))
    return dict(data=data, flags=flags, early_ps=math.floor(early), late_ps=math.ceil(late),
                rise_slew_ps=rise, fall_slew_ps=fall, pulse_floor_ps=width["min_period_ps"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("hamming", type=Path)
    parser.add_argument("table", type=Path)
    args = parser.parse_args()
    build = args.build.resolve()
    hd = args.hamming.resolve()
    table = json.loads(args.table.read_text())
    block = json.loads((build / "results.json").read_text())[TOP]
    bridge = build / "route" / TOP
    summary = json.loads((hd / "summary.json").read_text())
    if not table["feasible"] or report.digest(hd / "routed.v") != table["sha256"]["routed.v"]:
        raise ValueError("expected feasible table for the supplied Hamming layout")
    if (report.digest(hd / "summary.json") != table["sha256"]["summary.json"]
            or report.digest(hd / "routed.spef") != summary["sha256"]["routed.spef"]):
        raise ValueError("Hamming route changed")
    for file in ("routed.v", "routed.spef"):
        if report.digest(bridge / file) != block["sha256"][file]:
            raise ValueError("bridge route changed")
    files = [hd / "routed.v", hd / "routed.spef", args.table, HERE / "sink.v", HERE / "output.tcl"]
    results = {}
    for c in report.CORNERS:
        point = table["scenarios"][c[:2]]["point"]
        lib = Path(os.environ["SKY130HD"]).resolve() / (report.PREFIX + c + ".lib")
        if report.digest(lib) != block["sha256"][lib.name]:
            raise ValueError("changed Liberty file")
        output = {str(p): screen(build / "readout" / c / str(p), hd, bridge, lib, p) for p in (0, 5)}
        results[c] = dict(period_ps=point["period_ps"], short_ps=point["short_ps"],
                          short_half_ps=point["short_half_ps"], output=output)
    report.dump(build / "readout.json", dict(bridge=block, corners=results,
                sha256={path.name: report.digest(path) for path in files}))
    print(build / "readout.json")
    for c, point in results.items():
        for p in point["output"]:
            slack = margins(block, c, point, p)
            print(c, p, slack)
            if min(slack.values()) < 0:
                raise SystemExit("bridge or consumer timing failed")


if __name__ == "__main__":
    main()
