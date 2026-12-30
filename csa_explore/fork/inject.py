"""Propagate measured output crossings from the _493_ fanout through csa1."""

import argparse
from collections import defaultdict
import csv
import math
from pathlib import Path

from run import BUILD, CORNERS, PREFIX, SOURCE, inputs, measure, replace_once, result, save


def cut(folder):
    # Keep the old driver in place with its original approximate total load.
    # The measured crossings already include the delay up to _493_/Y.
    verilog = (SOURCE / "routed.v").read_text()
    verilog = replace_once(verilog, " (clk,", " (clk, wp_proxy,")
    verilog = replace_once(verilog, " input clk;", " input clk;\n input wp_proxy;")
    verilog = replace_once(verilog, ".Y(_181_)", ".Y(wp_driver)")
    verilog = replace_once(verilog, " wire _181_;", " wire wp_driver;")
    if verilog.count("(_181_)") != 2:
        raise ValueError("Unexpected fanout of _493_/Y")
    verilog = verilog.replace("(_181_)", "(wp_proxy)")
    spef = (SOURCE / "routed.spef").read_text()
    spef = replace_once(spef, "*91 _181_", "*91 wp_proxy")
    spef = replace_once(spef, "*PORTS\n", "*PORTS\nwp_proxy I\n")
    spef = replace_once(spef, f"*I *578:Y O *D {PREFIX}a21oi_1", "*P wp_proxy I")
    spef = spef.replace("*578:Y", "wp_proxy")
    spef += """*D_NET wp_driver 0.0095
*CONN
*I *578:Y O *D sky130_fd_sc_hd__a21oi_1
*CAP
1 *578:Y 0.0095
*RES
*END
"""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "routed.v").write_text(verilog)
    (folder / "routed.spef").write_text(spef)


def constraints(folder, arrivals):
    lines = []
    for edge, samples in arrivals.items():
        for sense, pick in (("min", min), ("max", max)):
            time, slew = pick(samples)
            flags = f"-{edge} -{sense}"
            lines.append(f"set_input_delay -clock clk -add_delay {flags} {time / 1000} [get_ports wp_proxy]")
            lines.append(f"set_input_transition {flags} {slew / 1000} [get_ports wp_proxy]")
    (folder / "injection.tcl").write_text("\n".join(lines) + "\n")


def samples(path, corner):
    raw = SOURCE / corner / "internal.tsv"
    values = next(line.split()[1:] for line in raw.read_text().splitlines() if line.startswith("_493_/Y"))
    values = [round(1000 * float(t), 3) for t in values]
    bounds = {"rise": values[0::2], "fall": values[1::2]}
    models = defaultdict(lambda: defaultdict(list))
    anchors = defaultdict(set)
    with path.open() as stream:
        for row in csv.DictReader(stream):
            if row["corner"] != corner.split("_")[0] or row["kind"] != "phase":
                continue
            edge, time = row["edge"], float(row["input_ps"])
            lo, hi = bounds[edge]
            if lo <= time <= hi:
                if time in (lo, hi):
                    anchors[row["cell"]].add((edge, time))
                sample = None
                if row["status"] == "ok":
                    sample = (float(row["output_ps"]), float(row["slew_ps"]))
                models[row["cell"]][edge].append(sample)
    if not models or any(len(anchors[name]) != 4 for name in models):
        raise ValueError(f"Missing measured fork extrema in {path} for {corner}")
    return models


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--corner", choices=CORNERS, nargs="+", default=CORNERS)
    args = parser.parse_args()
    baseline, libs = inputs(args.corner)
    measured = {corner: samples(args.path, corner) for corner in libs}
    rows = []
    for corner, lib in libs.items():
        for model, arrivals in measured[corner].items():
            if any(None in edge for edge in arrivals.values()):
                rows.append(dict(case=model, corner=corner.split("_")[0], status="incomplete"))
                continue
            folder = BUILD / "proxy" / model / corner
            cut(folder)
            constraints(folder, arrivals)
            measure(folder, lib, 10000)
            row = result(folder, model, corner, 10000, baseline[corner])
            times = [time for samples_by_edge in arrivals.values() for time, _ in samples_by_edge]
            row.update(status="measured", proxy_early_ps=min(times), proxy_late_ps=max(times))
            floor = math.ceil(max(times)) - math.floor(min(times)) + 40
            if floor > row["internal_floor_ps"]:
                row.update(internal_floor_ps=floor, limiting_pin="wp_proxy")
            rows.append(row)
            print(folder.relative_to(BUILD), flush=True)
    save(BUILD / "injected.csv", rows)


if __name__ == "__main__":
    main()
