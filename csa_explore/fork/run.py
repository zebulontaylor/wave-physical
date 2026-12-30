"""Compare changes at the two carry forks on the saved csa1 wiring."""

import argparse
import csv
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / "build/trials/csa1/route/dot4csa_wave"
BUILD = ROOT / "build/csa_fork"
sys.path.insert(0, str(ROOT / "scripts"))
from screen import CORNERS, PREFIX, check_annotation, endpoints, internals, run
from pulse import check_pulses

# Each tuple names the added cell at _493_, its extra capacitive load in fF,
# and the added cell at _492_. The original fanout trees stay on the outputs.
CASES = {
    "raw": ("", 0, ""),
    "load": ("", 11.36, ""),
    "buf": ("buf_1", 0, ""),
    "buf_load": ("buf_1", 2, ""),
    "short_delay": ("dlygate4sd1_1", 0, ""),
    "delay": ("dlygate4sd3_1", 0, ""),
    "delay_pair": ("dlygate4sd3_1", 0, "dlygate4sd3_1"),
    "latch": ("dlxtn_1", 0, ""),
    "latch_pair": ("dlxtn_1", 0, "dlxtn_1"),
}
# Instance, pin, net and corresponding SPEF identifiers.
FORKS = {
    493: ("a21oi_1", "Y", "_181_", "*578", "*91"),
    492: ("maj3_1", "X", "_180_", "*577", "*90"),
}


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected one occurrence of {old!r}")
    return text.replace(old, new)


def add_cap(net, point, ff):
    """Add a lumped load at an existing node. SPEF uses pF."""
    head, body = net.split("\n", 1)
    name, cap = head.rsplit(" ", 1)
    count = len(body.split("*CAP\n")[1].split("*RES\n")[0].splitlines())
    body = replace_once(body, "*RES\n", f"{count + 1} {point} {ff / 1000}\n*RES\n")
    return f"{name} {float(cap) + ff / 1000}\n{body}"


def insert_cell(verilog, nets, number, kind, extra):
    driver, pin, wire, ident, net = FORKS[number]
    name = f"wp_{number}"
    upstream = f"{name}_in"
    old_pin = f"{ident}:{pin}"
    if kind:
        latch = kind == "dlxtn_1"
        data, out = ("D", "Q") if latch else ("A", "X")
        gate = ", .GATE_N(clknet_2_3__leaf_clk)" if latch else ""
        verilog = replace_once(verilog, f".{pin}({wire})", f".{pin}({upstream})")
        cell = f" {PREFIX}{kind} {name} (.{data}({upstream}), .{out}({wire}){gate});"
        verilog = replace_once(verilog, "endmodule", f" wire {upstream};\n{cell}\nendmodule")
        nets[net] = nets[net].replace(old_pin, f"{name}:{out}")
        nets[net] = replace_once(nets[net], f"O *D {PREFIX}{driver}", f"O *D {PREFIX}{kind}")
        # Local connection estimate, split equally between the two pins.
        nets[upstream] = f"""*D_NET {upstream} 0.00015
*CONN
*I {old_pin} O *D {PREFIX}{driver}
*I {name}:{data} I *D {PREFIX}{kind}
*CAP
1 {old_pin} 0.000075
2 {name}:{data} 0.000075
*RES
1 {old_pin} {name}:{data} 2
*END
"""
        old_pin = f"{name}:{out}"
        if latch:
            # Tap the existing leaf that drives the bit 8 and 9 receivers.
            clock = nets["*334"]
            gate_pin = f"{name}:GATE_N"
            clock = replace_once(clock, "*CONN\n", f"*CONN\n*I {gate_pin} I *D {PREFIX}{kind}\n")
            clock = add_cap(clock, gate_pin, 0.15)
            index = len(clock.split("*RES\n")[1].split("*END")[0].splitlines()) + 1
            nets["*334"] = replace_once(clock, "*END", f"{index} *334:93 {gate_pin} 2\n*END")
    if extra:
        nets[net] = add_cap(nets[net], old_pin, extra)
    return verilog


def stage(folder, case):
    verilog = (SOURCE / "routed.v").read_text()
    spef = (SOURCE / "routed.spef").read_text()
    head, *sections = spef.split("*D_NET ")
    nets = {s.split()[0]: "*D_NET " + s for s in sections}
    first, extra, second = CASES[case]
    verilog = insert_cell(verilog, nets, 493, first, extra)
    verilog = insert_cell(verilog, nets, 492, second, 0)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "routed.v").write_text(verilog)
    (folder / "routed.spef").write_text(head + "".join(nets.values()))


def measure(folder, lib, period):
    run(["sta", "-no_init", "-exit", str(HERE / "measure.tcl")], folder,
        "sta.log", LIB=str(lib), PERIOD=str(period / 1000))
    log = (folder / "sta.log").read_text()
    if "Warning:" in log:
        raise ValueError(f"Check warnings in {folder / 'sta.log'}")
    check_annotation(folder / "parasitics.rpt")
    if (folder / "limits.rpt").read_text().strip():
        raise ValueError(f"Electrical limit violation in {folder / 'limits.rpt'}")


def read_checks(folder):
    with (folder / "paths.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            for key in ("arrival_ps", "capture_latency_ps", "margin_ps", "slack_ps"):
                row[key] = float(row[key])
            yield row


def capture_bounds(paths):
    """Return the first safe capture and the last safe capture minus T, in ps."""
    first = max(math.ceil(r["arrival_ps"] - r["capture_latency_ps"]) +
                math.ceil(r["margin_ps"]) + 20 for r in paths if r["sense"] == "max")
    last = min(math.floor(r["arrival_ps"] - r["capture_latency_ps"]) -
               math.ceil(r["margin_ps"]) - 20 for r in paths if r["sense"] == "min")
    return first, last


def result(folder, case, corner, period, baseline):
    checks = list(read_checks(folder))
    data = [r for r in checks if r["pin"].startswith("_")]
    latches = [r for r in checks if r["pin"].startswith("wp_")]
    expected = {f"_{i}_/D" for i in range(502, 512)}
    if len(data) != 40 or {r["pin"] for r in data} != expected:
        raise ValueError(f"Missing output check in {folder}")
    internal = {p["name"] for p in baseline["internal"]}
    for number, cell in zip((493, 492), CASES.get(case, ())[::2]):
        if cell:
            pin = "Q" if cell == "dlxtn_1" else "X"
            internal.add(f"wp_{number}/{pin}")
    pins = internals(folder / "arrivals.tsv", internal, 20)
    if case == "raw":
        if pins != baseline["internal"]:
            raise ValueError(f"Changed csa1 internal arrivals in {folder}")
        # Reuse the standard conversion, including its per-transition slack checks.
        if endpoints(folder / "paths.tsv", expected) != baseline["endpoints"]:
            raise ValueError(f"Changed csa1 output arrivals in {folder}")
    limiting = max(pins, key=lambda p: p["late_ps"] - p["early_ps"])
    floor = limiting["late_ps"] - limiting["early_ps"] + limiting["guard_ps"] + 20
    row = dict(case=case, corner=corner.split("_")[0], period_ps=period if latches else "",
               internal_floor_ps=floor, limiting_pin=limiting["name"])
    first, last = capture_bounds(data)
    row.update(bank_first_ps=first, bank_last_minus_period_ps=last)
    for num in (8, 9):
        paths = [r for r in data if r["pin"] == f"_{502 + num}_/D"]
        lo = min(paths, key=lambda p: p["arrival_ps"])
        hi = max(paths, key=lambda p: p["arrival_ps"])
        early, late = math.floor(lo["arrival_ps"]), math.ceil(hi["arrival_ps"])
        # For two-cycle capture, the earliest and latest safe capture times
        # differ by T minus this bound. Keep both polarities in the checks.
        first, last = capture_bounds(paths)
        row.update({f"b{num}_early_ps": early, f"b{num}_late_ps": late,
                    f"b{num}_span_ps": late - early, f"b{num}_min_period_ps": first - last,
                    f"b{num}_early_path": lo["path"], f"b{num}_late_path": hi["path"]})
    if latches:
        # OpenSTA reports zero setup slack for a latch that borrows time.
        # Recover the actual margin against the closing edge from the pulse width.
        low = {line.split()[0]: 1000 * float(line.split()[3])
               for line in (folder / "pulse.rpt").read_text().splitlines()
               if line.startswith("wp_") and "(low)" in line}
        slack = []
        for r in latches:
            if r["sense"] == "max":
                gate = r["pin"].replace("/D", "/GATE_N")
                close = period / 2 + r["capture_latency_ps"] + low[gate]
                slack.append(close - r["margin_ps"] - r["arrival_ps"])
            else:
                slack.append(r["slack_ps"])
        row["latch_slack_ps"] = math.floor(min(slack) - 20)
        pulse = (folder / "pulse.rpt").read_text().strip().splitlines()[3:]
        row["pulse_slack_ps"] = math.floor(1000 * min(float(line.split()[4]) for line in pulse) - 20)
    else:
        clocks = {f"_{i}_/CLK" for i in range(502, 544)}
        row["pulse_floor_ps"] = check_pulses(folder / "pulse.rpt", clocks, 20)["min_period_ps"]
    return row


def inputs(corners):
    summary = json.loads((SOURCE / "summary.json").read_text())
    timing = json.loads((SOURCE / "timing.json").read_text())
    baseline = {c["name"]: c for c in timing["corners"]}
    libs = {c: Path(os.environ["SKY130HD"]) / f"{PREFIX}{c}.lib" for c in corners}
    for path in [SOURCE / "routed.v", SOURCE / "routed.spef", SOURCE / "timing.json", *libs.values()]:
        if sha256(path.read_bytes()).hexdigest() != summary["sha256"][path.name]:
            raise ValueError(f"csa1 checksum mismatch for {path}")
    return baseline, libs


def save(path, rows):
    with path.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, nargs="+", default=list(CASES))
    parser.add_argument("--corner", choices=CORNERS, nargs="+", default=CORNERS)
    args = parser.parse_args()
    baseline, libs = inputs(args.corner)
    rows = []
    for case in args.case:
        for corner, lib in libs.items():
            if case.startswith("latch") and corner != CORNERS[0]:
                continue
            for period in (3000, 3444) if case.startswith("latch") else (10000,):
                folder = BUILD / case / corner / str(period)
                stage(folder, case)
                measure(folder, lib, period)
                rows.append(result(folder, case, corner, period, baseline[corner]))
                print(folder.relative_to(BUILD), flush=True)
    save(BUILD / "results.csv", rows)


if __name__ == "__main__":
    main()
