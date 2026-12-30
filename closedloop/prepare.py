#!/usr/bin/env python3
"""Combine routed arithmetic and sensor exports with the automatic clock controller."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONTROLLER = ROOT.parent / "wave-array/calibration/wave_clock.sv"
sys.path[:0] = [str(ROOT), str(ROOT / "gate"), str(ROOT.parent / "wave-eda")]
from calibration import autotune
from gate import trial

TAGS = ("tt", "ff", "ss")
SETUP = """        if (!$value$plusargs("trace=%s", trace))
            $fatal(1, "Need a trace file");
        latency = 2;
        period_ps = 100000; // Start the shared watchdog before the first request.
        cal_log = $fopen({trace.substr(0, trace.len()-12), "_calibration.log"}, "w");
        q_log = $fopen({trace.substr(0, trace.len()-12), "_q.log"}, "w");
        if (!cal_log || !q_log) $fatal(1, "Cannot open trace");"""

FINISH = """        @(negedge ref_clk);
        recalibrate = 1;
        $fdisplay(cal_log, "RETUNE %0d", now_fs());
        @(negedge ref_clk);
        recalibrate = 0;
        wait (!clk_req && !locked);
        restarting = 1;
        data = stream[0];
        for (int i = 1; i < 4; i++) begin
            @(posedge capture_clk[0]);
            #(period_ps / 2.0);
            data = stream[i];
        end
        wait (&resumed);
        @(negedge clk);
        #1;
        $fclose(cal_log);
        $fclose(q_log);"""


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def validate_table(table):
    if (table["feasible"] is not True or table["reference_ps"] != 10000
            or table["hold_cycles"] != 8 or table["sensor_bits"] != 2 or len(table["entries"]) != 3
            or type(table["step_ps"]) is not int or table["step_ps"] <= 0 or table["step_ps"] % 2):
        raise ValueError("expected a feasible three-code table for the two-tap 10 ns sensor")
    codes = {}
    expected = {1: 3, 2: 1, 3: 0}
    for row in table["entries"]:
        code, period = row["clk_code"], row["period_ps"]
        if (type(code) is not int or code in codes or code not in expected
                or type(row["lo"]) is not int or type(row["hi"]) is not int
                or (row["lo"], row["hi"]) != (expected[code], expected[code])
                or type(period) is not int or not 0 < period <= 25600
                or period % table["step_ps"]):
            raise ValueError("invalid or repeated clock code, tap range or period")
        codes[code] = period
    if not codes[1] < codes[2] < codes[3]:
        raise ValueError("periods must increase with clock code")
    return codes


def models(paths):
    """Both exports can use the same cell. Its logic and specify paths must agree."""
    definitions = {}
    for path in paths:
        text = path.read_text()
        chunks = re.findall(r"^module (\w+)\((.*?^endmodule)", text, re.M | re.S)
        if not chunks or len(chunks) != text.count("endmodule") or not text.startswith("`timescale 1ps/1fs"):
            raise ValueError(f"unexpected cell model format in {path}")
        for name, body in chunks:
            if definitions.setdefault(name, body) != body:
                raise ValueError(f"conflicting models for {name}")
    return "`timescale 1ps/1fs\n\n" + "\n\n".join(
        f"module {name}({body}" for name, body in definitions.items()) + "\n"


def bench(name, tile, table):
    codes = validate_table(table)
    clock = (HERE / "source.sv.in").read_text().replace("@REFERENCE_PS@", str(table["reference_ps"]))
    clock = clock.replace("@PERIOD_CODES@", "\n".join(
        f"                2'd{code}: period_ps = {codes[code]};" for code in sorted(codes)))
    annotations = trial.ANNOTATIONS.replace("@TRIAL@", name)
    for tag in TAGS:
        line = f'        $sdf_annotate("../gate/{name}/{tag}.sdf", dut, , , "MAXIMUM");'
        sensor = f'        $sdf_annotate("../gate/{name}/sensor_{tag}.sdf", sensor, , , "MAXIMUM");'
        if annotations.count(line) != 1:
            raise ValueError("expected one tile SDF per corner")
        annotations = annotations.replace(line, line + "\n" + sensor)
    source = trial.bench(name, tile, clock=clock, setup=SETUP, annotations=annotations, finish=FINISH)
    if "capture_cycles" in table:
        from closedloop.three import extend
        return extend(source, table, CONTROLLER.read_text())
    return source


def read_gate(folder):
    info = json.loads((folder / "manifest.json").read_text())
    for name in ("timing.json", "cells.v", "routed.v"):
        if digest(folder / name) != info["sha256"][name]:
            raise ValueError(f"stale export {folder / name}")
    for tag in TAGS:
        if digest(folder / (tag + ".sdf")) != info["annotation"][tag]["sdf_sha256"]:
            raise ValueError(f"stale {tag} SDF in {folder}")
    return info


def prepare(gate, sensor, table_path, name):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name):
        raise ValueError("expected a fresh trial name under build/gate")
    tile, monitor = read_gate(gate), read_gate(sensor)
    if (monitor["top"] != "delay_sensor_wave" or monitor["launches"] != ["launch"]
            or monitor["captures"] != ["sample0", "sample1"]):
        raise ValueError("expected the routed two-tap delay sensor")
    for lib, checksum in tile["source_sha256"].items():
        if lib.endswith(".lib") and monitor["source_sha256"][lib] != checksum:
            raise ValueError(f"mismatched SKY130 library {lib}")
    _, interface = trial.checked_interface(gate, tile)
    if "custom" in tile:
        trial.custom.saved(gate, tile)
    if (tile["middles"] or not tile["top"].endswith("_wave")
            or any(tile[k] != v for k, v in interface.items() if k != "check_launch_clocks")):
        raise ValueError("arithmetic interface differs from exported manifest")
    sensor_report = sensor.parent / "results.json"
    report = autotune.read(sensor_report)
    if (report["annotation"] != monitor["annotation"] or
            any(report["sha256"][k] != v for k, v in monitor["sha256"].items())):
        raise ValueError("stale sensor characterization")
    table = autotune.read(table_path)
    clock = {k: table[k] for k in ("step_ps", "jitter_ps", "drift_ppm")}
    if "capture_cycles" in table:
        clock["capture_cycles"] = table["capture_cycles"]
    if "launch_aware" in table:
        clock["launch_aware"] = table["launch_aware"]
    if "ocv_ppm" in table:
        clock["ocv_ppm"] = table["ocv_ppm"]
    autotune.compare(table_path, autotune.generate(ROOT / tile["route"], gate, sensor_report, **clock))
    tile["check_launch_clocks"] = True
    source = bench(name, tile, table)
    cells = models([gate / "cells.v", sensor / "cells.v"])
    out = ROOT / "build/gate" / name
    out.mkdir()
    files = {"routed.v": gate / "routed.v", "timing.json": gate / "timing.json",
             "sensor.v": sensor / "routed.v", "sensor_manifest.json": sensor / "manifest.json",
             "sensor_timing.json": sensor / "timing.json", "controller.sv": CONTROLLER,
             "table.json": table_path, "directional.json": gate / "directional.json"}
    if "custom" in tile:
        files[trial.custom.FILE] = gate / trial.custom.FILE
    for tag in TAGS:
        files[f"{tag}.sdf"] = gate / f"{tag}.sdf"
        files[f"sensor_{tag}.sdf"] = sensor / f"{tag}.sdf"
    for dst, src in files.items():
        shutil.copyfile(src, out / dst)
    (out / "gate_tb.sv").write_text(source)
    if "capture_cycles" in table:
        (out / "capture_cycles.txt").write_text("3\n")
    (out / "cells.v").write_text(cells)
    tile["sha256"] = {p.name: digest(p) for p in sorted(out.iterdir())}
    (out / "manifest.json").write_text(json.dumps(tile, indent=2) + "\n")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate", type=Path, help="arithmetic export from gate/trial.py")
    parser.add_argument("sensor", type=Path, help="sensor gate export")
    parser.add_argument("table", type=Path, help="JSON from wave-eda/calibration/autotune.py")
    parser.add_argument("name", help="fresh directory name in build/gate")
    args = parser.parse_args()
    try:
        print(prepare(args.gate, args.sensor, args.table, args.name))
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
