#!/usr/bin/env python3
"""Recheck CAE snapshots and emit the measured presets, failures and manual controls."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.gate.assemble import ARCHIVE, digest, prepare, read
from pvt.gate.check import check, inputs, vcs


def run(logs):
    text = (logs / "summary.log").read_text()
    if f"VCS {vcs.BASELINE}  top gate_tb" not in text:
        raise ValueError(f"{logs.name} did not run the pinned VCS")
    regression, = re.findall(r"^Regression exit code (\d+)$", text, re.M)
    validation, = re.findall(r"^Log transfer exit code 0, validation exit code (\d+)$", text, re.M)
    info = read(logs / "manifest.json")
    name = inputs(logs, logs, info)
    results = check(logs, logs)
    failed = any(not r["passed"] for r in results.values())
    if bool(int(regression)) != failed or bool(int(validation)) != failed:
        raise ValueError(f"unexpected regression or validation exit in {logs}")
    for tag, r in results.items():
        if r["outcome"] not in ("pass", "wrong_q", "fault"):
            raise ValueError(f"inspect {logs.name} {tag} {r['errors']}")
        case = dict(corner=tag, preset="retuned" if info["retune"] else "nominal",
                    trial=name, run=logs.name, summary_sha256=digest(logs / "summary.log"),
                    regression_exit=int(regression), validation_exit=int(validation),
                    lib_sha256=info["source_sha256"][f"sky130_fd_sc_hd__{tag}.lib"],
                    sdf_sha256=r["annotation"]["sdf_sha256"],
                    sensor_sdf_sha256=r["sensor_annotation"]["sdf_sha256"])
        case.update({k: r[k] for k in ("rise", "fall", "clk_code", "period_ps", "outcome",
                                       "checked", "restart_words", "first_bad_launch")})
        if r["passed"]:
            cal = r["calibration"]
            case.update(first_source_fs=cal["first_source_fs"], drain_cycles=cal["drain_cycles"],
                        restart_fs=cal["restart_fs"])
        yield case, info.get("after_startup", False)


def collect(folders):
    cases, diagnostics = {}, {}
    for folder in folders:
        for case, late in run(folder):
            key = (case["preset"], case["corner"])
            dest = diagnostics if late else cases
            if key in dest:
                raise ValueError(f"duplicate measurement for {key}")
            dest[key] = case
    for key, case in diagnostics.items():
        primary = cases[key]
        for field in ("clk_code", "period_ps", "sdf_sha256", "sensor_sdf_sha256", "outcome"):
            if primary[field] != case[field]:
                raise ValueError(f"{key} inconsistent startup diagnostic")
        primary["post_startup_bad_launch"] = case["first_bad_launch"]
        primary["diagnostic"] = {k: case[k] for k in ("trial", "run", "summary_sha256",
                                                        "regression_exit", "validation_exit")}
    return dict(layout="tile_cm3100", vcs=vcs.BASELINE, seed=read(ARCHIVE / "manifest.json")["seed"],
                controller_sha256=digest(prepare.CONTROLLER), table_sha256=digest(ARCHIVE / "table.json"),
                cases=[cases[key] for key in sorted(cases)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="+")
    args = parser.parse_args()
    print(json.dumps(collect(args.logs), indent=2))
