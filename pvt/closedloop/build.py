#!/usr/bin/env python3
"""Combine a routed four-tap monitor, clock controller and routed datapath for wave-pvt."""

import argparse
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from pvt.closedloop import control
from pvt.gate import assemble
from pvt.gate.assemble import ARCHIVES, prepare, read, trial
from calibration.pvt.table import build as generate_table

RTL = ROOT.parent / "wave-array/calibration/pvt"
TABLE = ROOT.parent / "wave-eda/calibration/pvt/table.json"
LIBRARIES = HERE.parent / "lib/manifest.json"
TABLES = {"tile_cm3100": TABLE, "binary_dot": TABLE.with_name("binary_dot.json"),
          "tile_r3": TABLE.with_name("tile_r3.json")}
DATAPATHS = {name: HERE.parent / f"datapath/{name}.json" for name in TABLES}
BOUNDS = HERE.parent / "monitor/bounds.json"
SAMPLES = [f"sample{bit}" for bit in range(4)]
RTL_FILES = ("pvt_decode.sv", "wave_clock_pvt.sv")
MIXED = ("mixed4", "mixed4r")
RESTART = """
    // Check the physical launch clocks again before the four D/Q checks
    // in the shared restart monitor.
    for (genvar j = 0; j < N; j++) begin : restart_launch
        initial begin
            wait (restarting);
            for (int i = 0; i < 4; i++) begin
                @(posedge launch_clk[j]);
                if (launch_d[j] !== stream[i][j])
                    $fatal(1, "Wrong restart launch %0d bit %0d", i, j);
                #(0.9 * period_ps);
                if (launch_q[j] !== stream[i][j])
                    $fatal(1, "Wrong restart launch Q %0d bit %0d", i, j);
            end
        end
    end"""


def presets(table):
    """Reject ambiguous codes, overlapping signatures and invalid source settings."""
    if (table["reference_ps"], table["hold_cycles"]) != (10000, 13):
        raise ValueError("expected thirteen 10 ns clocks per probe level")
    codes = {}
    counts = set()
    covered = set()
    for row in table["entries"]:
        code, period, signature = row["clk_code"], row["period_ps"], row["counts"]
        if (type(code) is not int or not 1 <= code < 16 or code in codes
                or type(period) is not int or not 0 < period <= 25600 or period % 100
                or period not in row["grid_ps"] or row["margin_fs"] < 0
                or len(signature) != 4 or any(type(k) is not int or not 1 <= k <= 10 for k in signature)
                or signature != sorted(signature) or tuple(signature) in counts
                or not row["corners"] or covered.intersection(row["corners"])
                or len(set(row["corners"])) != len(row["corners"])):
            raise ValueError(f"invalid or ambiguous preset {row}")
        codes[code] = period
        counts.add(tuple(signature))
        covered.update(row["corners"])
    if len(codes) < 2:
        raise ValueError("need two distinct valid signatures to test inconsistent readings")
    return codes


def sources(table):
    if table.get("monitor") in MIXED:
        return runpy.run_path(str(RTL.parent / "mixed/check.py"))["sources"](table)
    runpy.run_path(str(RTL / "check.py"))["verify_table"](table)
    return {name: (RTL / name).read_text() for name in RTL_FILES}


def controller(table):
    rtl = sources(table)
    return "\n".join([*(rtl[name] for name in RTL_FILES), prepare.CONTROLLER.read_text()])


def regenerate(table, bounds):
    args = DATAPATHS[table["design"]], bounds, table["mismatch_ppm"]
    if table.get("monitor") in MIXED:
        from calibration.pvt import mixed
        if table.get("profile") == "fastest":
            return mixed.build(*args, variant=table["monitor"], profile="fastest")
        return mixed.build(*args, variant=table["monitor"])
    return generate_table(*args)


def challenges(table):
    first, other = sorted(table["entries"], key=lambda row: row["clk_code"])[:2]
    def literal(values):
        return "".join(f"{number:x}" for number in values)
    unused = next([k]*4 for k in range(10, 0, -1)
                  if all(row["counts"] != [k]*4 for row in table["entries"]))
    return ((HERE / "challenges.sv.in").read_text()
            .replace("@VALID@", literal(first["counts"])).replace("@OTHER@", literal(other["counts"]))
            .replace("@CODE@", str(first["clk_code"])).replace("@UNUSED@", literal(unused)))


def bench(name, info, cases, table):
    """Keep the clock model, handshakes and stream checks common to both monitors."""
    codes = presets(table)
    clock = (prepare.HERE / "source.sv.in").read_text()
    source = "\n".join(f"                4'd{code}: period_ps = {period};"
                       for code, period in sorted(codes.items()))
    edits = {"@REFERENCE_PS@": str(table["reference_ps"]), "@PERIOD_CODES@": source,
             "delay_sensor_wave sensor": "pvt_sensor_wave sensor",
             "wave_clock control": "wave_clock_pvt control",
             "wire [1:0] taps, clk_code": "wire [3:0] taps, clk_code",
             "logic [1:0] code": "logic [3:0] code",
             "b < 2; b++": "b < 4; b++",
             '    always @(posedge fault) $fatal(1, "Calibration fault");': challenges(table)}
    for pin, bus in (("CLK", "tap_clk"), ("D", "tap_d")):
        pins = ", ".join(f"sensor.{sample}.{pin}" for sample in reversed(SAMPLES))
        edits[f"wire [1:0] {bus} = {{sensor.sample1.{pin}, sensor.sample0.{pin}}}"] = (
            f"wire [3:0] {bus} = {{{pins}}}")
    for old, new in edits.items():
        if clock.count(old) != 1:
            raise ValueError(f"unexpected shared source template at {old}")
        clock = clock.replace(old, new)
    annotations = assemble.annotations(name, cases)
    if "control" in info:
        clock = control.direct(clock, info["control"]["samples"])
        annotations = control.annotate(annotations, name, cases)
    return trial.bench(name, info, clock=clock + RESTART, setup=prepare.SETUP,
                       annotations=annotations, finish=prepare.FINISH)


def selections(table):
    presets(table)
    return {tag: row for row in table["entries"] for tag in row["corners"]}


def build(name, monitor_dir, table_path, cases, gate=None):
    table = read(table_path)
    if table["feasible"] is not True or regenerate(table, monitor_dir / "bounds.json") != table:
        raise ValueError("table differs from the measured four-tap and datapath timing grids")
    supported = selections(table)
    libraries = read(LIBRARIES)["corners"]
    if set(supported) != {key for key, row in libraries.items() if row["in_range"]}:
        raise ValueError("expected one approved preset for every in-range library")
    sensor = monitor_dir / "gate"
    monitor = read(sensor / "manifest.json")
    if (monitor["top"] != "pvt_sensor_wave" or monitor["launches"] != ["launch"]
            or monitor["captures"] != SAMPLES or monitor["middles"]):
        raise ValueError("wrong monitor register banks")
    bounds = read(monitor_dir / "bounds.json")
    if any(bounds["sha256"][file] != checksum for file, checksum in monitor["sha256"].items()):
        raise ValueError("monitor models or route differ from the characterized taps")
    for tag, row in bounds["corners"].items():
        if (row["sdf_sha256"] != monitor["annotation"][tag]["sdf_sha256"]
                or row["lib_sha256"] != libraries[tag]["sha256"]):
            raise ValueError(f"{tag} monitor annotation differs from its timing report")
    cases = cases or sorted(libraries)
    stops = [tag for tag in cases if tag not in supported]
    extra = {"controller": "pvt_closedloop"}
    rtl = controller(table)
    if gate is not None:
        extra["control"] = control.metadata(gate, cases, sources(table))
        rtl += control.SEPARATOR + (gate / "routed.v").read_text()
    with TemporaryDirectory() as temp:
        source = Path(temp) / "controller.sv"
        source.write_text(rtl)
        return assemble.stage(name, cases, sensor, controller=source, table=table_path, stops=stops,
                              design=table["design"], info_extra=extra, control=gate,
                              make_bench=lambda *args: bench(*args, table))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="new directory name under build/gate")
    parser.add_argument("monitor", type=Path, help="four-tap build containing gate/ and bounds.json")
    parser.add_argument("cases", nargs="*", help="default is every characterized library")
    parser.add_argument("--in-range", action="store_true", help="select only qualified supply points")
    parser.add_argument("--table", type=Path, default=TABLE)
    parser.add_argument("--control", type=Path, help="gate export of the routed controller")
    args = parser.parse_args()
    try:
        if args.in_range:
            if args.cases:
                parser.error("select either individual cases or --in-range")
            args.cases = sorted(k for k, row in read(LIBRARIES)["corners"].items() if row["in_range"])
        print(build(args.name, args.monitor, args.table, args.cases, args.control))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
