#!/usr/bin/env python3
"""Map each top once and emit a multi-corner input for wave-eda."""

import argparse
import csv
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from pulse import check_pulses

ROOT = Path(__file__).resolve().parents[1]
DESIGNS = {
    # Sibling repo, launch bits, output bits, intermediate bits in the pipeline.
    "dot4": ("wave-array", 32, 10, 32),
    "sll": ("wave-rv32", 37, 32, 34),
    "parity": ("wave-array", 64, 1, 8),
}
CORNERS = ("tt_025C_1v80", "ff_n40C_1v95", "ss_n40C_1v40")
PREFIX = "sky130_fd_sc_hd__"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def dump(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n")


def run(cmd, folder, logfile, **env):
    log = folder / logfile
    with log.open("w") as f:
        proc = subprocess.run(cmd, cwd=folder, env={**os.environ, **env},
                              stdout=f, stderr=subprocess.STDOUT)
    output = log.read_text()
    if proc.returncode or "Error:" in output:
        tail = "\n".join(output.splitlines()[-12:])
        sys.exit(f"{cmd[0]} failed (exit {proc.returncode}). See {log}\n{tail}")


def synthesize(folder, top, rtl, tt, extra_rtl=()):
    # Each shift-amount bit can drive an entire mux bank.
    post_map = ("chtype -set sky130_fd_sc_hd__dfxtp_2 w:shamt_q %x1 t:sky130_fd_sc_hd__dfxtp_1 %i"
                if top.startswith("sll_") else "")
    # Unused constant bits in the compressor's internal vectors otherwise
    # appear as a ground net in TritonRoute. Split only internal nets.
    if top.startswith(("dot4csa_", "tiledcsa_", "dot4compact_")):
        post_map = "splitnets\nclean -purge"
    sources = " ".join(f'"{p}"' for p in (*extra_rtl, rtl))
    read_rtl = f"read_verilog -sv {sources}"
    if top == "dot4compact_wave":
        # Load the structural implementation's cells before hierarchy checks.
        read_rtl = (f"read_verilog -sv -D SKY130_COMPACT {sources}\n"
                    f'read_liberty -lib -ignore_miss_func "{tt}"')
        post_map += "\ndelete t:$scopeinfo\nrename -hide c:*"
    (folder / "map.ys").write_text(f"""{read_rtl}
synth -top {top} -flatten -noabc
dfflibmap -liberty "{tt}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{tt}"
clean -purge
{post_map}
rename -enumerate
write_verilog -noattr -noexpr mapped.v
read_liberty -lib -ignore_miss_func "{tt}"
check -assert
tee -o stats.json stat -json -liberty "{tt}"
write_json mapped.json
""")
    run(["yosys", "map.ys"], folder, "yosys.log")


def clock_ranges(report, clocks, endpoints):
    """Bound the launch bank's clock delay relative to the capture bank in ps."""
    arrivals = {}
    with report.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            name = row["pin"]
            early, late = (1000 * float(row[key]) for key in ("rise_min_ns", "rise_max_ns"))
            if name in arrivals or not (0 <= early <= late < math.inf):
                raise ValueError(f"{report}: invalid or repeated clock pin {name}")
            arrivals[name] = math.floor(early), math.ceil(late)
    if clocks != arrivals.keys():
        raise ValueError(f"{report}: unexpected or missing clock pins")
    captures = {pin.removesuffix("/D") + "/CLK" for pin in endpoints}
    launches = clocks - captures
    lo = min(arrivals[p][0] for p in launches)
    hi = max(arrivals[p][1] for p in launches)
    first = min(arrivals[p][0] for p in captures)
    last = max(arrivals[p][1] for p in captures)
    return dict(launch_min_ps=lo, launch_max_ps=hi, capture_min_ps=first, capture_max_ps=last,
                launch_minus_capture_min_ps=lo - last, launch_minus_capture_max_ps=hi - first)


def inventory(folder, top, expected_counts=None):
    """Classify D pins independently of the STA path search."""
    mod = json.loads((folder / "mapped.json").read_text())["modules"][top]
    ports = mod["ports"]
    inputs = {bit for p, v in ports.items() if v["direction"] == "input" and p != "clk"
              for bit in v["bits"]}
    outputs = {bit for v in ports.values() if v["direction"] == "output" for bit in v["bits"]}
    launch, capture, middle, internal = set(), set(), set(), set()
    for inst, cell in mod["cells"].items():
        kind = cell["type"]
        if kind == "$scopeinfo":
            continue
        if not kind.startswith(PREFIX):
            raise ValueError(f"{top}: unmapped cell {inst} ({kind})")
        pins = cell["connections"]
        if kind.startswith(PREFIX + "dfxtp_"):
            if pins["CLK"] != ports["clk"]["bits"]:
                raise ValueError(f"{top}: unexpected clock at {inst}")
            if pins["D"][0] in inputs:
                launch.add(inst + "/D")
            elif pins["Q"][0] in outputs:
                capture.add(inst + "/D")
            else:
                middle.add(inst + "/D")
        else:
            internal.update(inst + "/" + p for p, d in cell["port_directions"].items()
                            if d == "output")
    design, variant = top.rsplit("_", 1)
    if expected_counts is None:
        _, n_in, n_out, n_mid = DESIGNS[design]
        expected_counts = (n_in, n_out, n_mid if variant == "pipe" else 0)
    observed = (len(launch), len(capture), len(middle))
    if variant == "wave" and middle:
        raise ValueError(f"{top}: wave path includes midpoint registers {sorted(middle)}")
    if observed != expected_counts:
        raise ValueError(f"{top}: launch/output/middle flop counts {observed}, expected {expected_counts}")
    return capture | middle, internal, {pin[:-1] + "CLK" for pin in launch | capture | middle}


def check_annotation(report):
    # OpenROAD adds dummy clock loads with intentionally disconnected outputs.
    lines = report.read_text().splitlines()
    drivers = [line.strip() for line in lines[1:-1]]
    if (not lines or lines[0] != f"Found {len(drivers)} unannotated drivers."
            or lines[-1] != "Found 0 partially unannotated drivers."
            or any(not re.fullmatch(r"clkload\d+/[XY]", d) for d in drivers)):
        raise ValueError(f"unexpected missing parasitics in {report}")


def endpoints(report, expected):
    checks = {(s, e) for s in ("min", "max") for e in ("rise", "fall")}
    rows = {name: {} for name in expected}
    with report.open() as f:
        for row in csv.DictReader(f, delimiter="\t"):
            pin, sense, edge = row["pin"], row["sense"], row["edge"]
            key = sense, edge
            if pin not in rows or key not in checks or key in rows[pin]:
                raise ValueError(f"{report}: unexpected or duplicate {pin} {key}")
            # Arrival includes launch latency and clock-to-Q. Translate into
            # the capture clock frame before applying an optional phase.
            arrival = float(row["arrival_ps"]) - float(row["capture_latency_ps"])
            margin = float(row["margin_ps"])
            slack = arrival - margin if sense == "min" else 10000 - arrival - margin
            if not math.isclose(slack, float(row["slack_ps"]), abs_tol=0.05):
                raise ValueError(f"{report}: slack mismatch for {pin} {key}")
            rows[pin][key] = arrival, margin

    pins = []
    for name, paths in sorted(rows.items()):
        missing = checks - paths.keys()
        if missing:
            raise ValueError(f"{report}: {name} missing {missing}")
        # Liberty setup and hold depend on the data transition. A late rise
        # and a large falling-edge setup requirement cannot describe one path.
        for edge in ("rise", "fall"):
            early, hold = paths["min", edge]
            late, setup = paths["max", edge]
            if not 0 <= early <= late:
                raise ValueError(f"{report}: invalid arrival range at {name}:{edge}")
            pins.append(dict(name=f"{name}:{edge}", early_ps=math.floor(early),
                             late_ps=math.ceil(late), setup_ps=math.ceil(setup),
                             hold_ps=math.ceil(hold)))
    return pins


def internals(report, expected, guard):
    values = {}
    for line in report.read_text().splitlines():
        name, *times = line.split()
        if name in expected:
            if name in values:
                raise ValueError(f"{report}: duplicate internal pin {name}")
            early_r, early_f, late_r, late_f = [float(t) * 1000 for t in times]
            if not (0 < early_r <= late_r and 0 < early_f <= late_f):
                raise ValueError(f"{report}: invalid arrival at {name}")
            values[name] = dict(name=name, early_ps=math.floor(min(early_r, early_f)),
                                late_ps=math.ceil(max(late_r, late_f)), guard_ps=guard)
    if expected != values.keys():
        raise ValueError(f"{report}: missing internal pins {expected - values.keys()}")
    return [values[name] for name in sorted(values)]


def screen(args, design, variant, libs, *, build=ROOT / "build", source=None,
           expected_counts=None, remap=True, extra_rtl=()):
    top = f"{design}_{variant}"
    source = source or ROOT.parent / DESIGNS[design][0] / "rtl" / f"{design}.sv"
    mapped = build / top
    folder = build / "route" / top if args.routed else mapped
    folder.mkdir(parents=True, exist_ok=True)
    for output in ("timing.json", "summary.json", "trial.json"):
        (folder / output).unlink(missing_ok=True)
    if remap and not args.routed:
        synthesize(mapped, top, source, libs[CORNERS[0]], extra_rtl)
    expected, logic, clocks = inventory(mapped, top, expected_counts)
    stats = json.loads((mapped / "stats.json").read_text())["modules"]["\\" + top]
    netlist = folder / ("routed.v" if args.routed else "mapped.v")
    files = [netlist, *libs.values()]
    env = {"PARASITICS": ""}
    if args.routed:
        mapped_v = mapped / "mapped.v"
        signature = (folder / "mapped.sha256").read_text().split()
        if not signature or signature[0] != digest(mapped_v):
            raise ValueError(f"{top}: mapped netlist changed. Run route/run.sh again.")
        files.append(mapped_v)
        spef = folder / "routed.spef"
        env["PARASITICS"] = str(spef)
        files.append(spef)
    else:
        files.extend([source, *extra_rtl])
    summary = dict(top=top, routed=args.routed, flops=len(clocks), endpoints=len(expected),
                   mapped_area_um2=stats["area"], sha256={p.name: digest(p) for p in files},
                   corners={})
    data = dict(uncertainty_ps=args.uncertainty_ps, corners=[])
    include = args.guard_ps is not None and variant == "wave"
    summary["endpoint_rows"] = 2 * len(expected)
    summary["internal_pins"] = len(logic) if include else 0
    for corner, lib in libs.items():
        work = folder / corner
        work.mkdir(exist_ok=True)
        (work / "internal.tsv").unlink(missing_ok=True)
        run(["sta", "-no_init", "-exit", str(ROOT / "scripts/measure.tcl")], work, "sta.log",
            TOP=top, NETLIST=str(netlist), LIB=str(lib), INTERNAL=str(int(include)), **env)
        log = (work / "sta.log").read_text()
        if "Warning:" in log:
            raise ValueError(f"inspect OpenSTA warnings in {work / 'sta.log'}")
        if args.routed:
            check_annotation(work / "parasitics.rpt")
        pins = endpoints(work / "paths.tsv", expected)
        result = dict(name=corner, endpoints=pins)
        if include:
            result["internal"] = internals(work / "internal.tsv", logic, args.guard_ps)
        data["corners"].append(result)
        early = min(p["early_ps"] for p in pins)
        late = max(p["late_ps"] for p in pins)
        violations = bool((work / "limits.rpt").read_text().strip())
        summary["corners"][corner] = dict(earliest_ps=early, latest_ps=late,
                                          pulse=check_pulses(work / "pulse.rpt", clocks,
                                                             args.uncertainty_ps),
                                          slew_or_cap_violations=violations)
        if args.routed and (getattr(args, "launch_clock_stages", 0)
                            or getattr(args, "capture_clock_stages", 0)):
            summary["corners"][corner]["clock"] = clock_ranges(work / "clock.tsv", clocks, expected)
        print(f"{top:10} {corner:13} {len(expected):2} D pins  {early:5}..{late:5} ps"
              + ("  inspect limits.rpt" if violations else ""))
    dump(folder / "timing.json", data)
    summary["sha256"]["timing.json"] = digest(folder / "timing.json")
    dump(folder / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", choices=DESIGNS, help="default: dot4 and sll")
    parser.add_argument("--uncertainty-ps", type=int, default=20)
    parser.add_argument("--guard-ps", type=int, help="include wave combinational outputs")
    parser.add_argument("--routed", action="store_true", help="use existing routed Verilog and SPEF")
    args = parser.parse_args()
    if args.uncertainty_ps < 0 or (args.guard_ps is not None and args.guard_ps < 0):
        parser.error("uncertainty and guard must be nonnegative")
    if not os.environ.get("SKY130HD"):
        parser.error("set SKY130HD to the directory containing SKY130 HD Liberty files")
    lib_dir = Path(os.environ["SKY130HD"]).resolve()
    libs = {c: lib_dir / (PREFIX + c + ".lib") for c in CORNERS}
    missing = [str(lib) for lib in libs.values() if not lib.is_file()]
    missing += [tool for tool in (["sta"] if args.routed else ["sta", "yosys"])
                if not shutil.which(tool)]
    if missing:
        parser.error("missing " + ", ".join(missing))
    try:
        for design in ([args.design] if args.design else ("dot4", "sll")):
            for variant in ("pipe", "wave"):
                screen(args, design, variant, libs)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
