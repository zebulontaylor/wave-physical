#!/usr/bin/env python3
"""Build a closed-loop PVT trial with the original tile, sensor and RTL controller."""

import argparse
import json
from pathlib import Path
import re
import runpy
import shutil
import sys
from hashlib import sha256
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARCHIVE = ROOT.parent / "wave-lab/reports/calibration/tile_cm3100"
ARCHIVES = {"tile_cm3100": ARCHIVE,
            "binary_dot": ROOT.parent / "wave-lab/examples/binary_dot/results",
            "tile_r3": ARCHIVE.parent / "robust/validation/tile_r3"}
PVT = ROOT / "build/pvt"
sys.path[:0] = [str(ROOT), str(ROOT / "closedloop")]
import prepare
from gate import launch, trial, check as pins
from prepare import digest, validate_table
from gate.check import read


def settings(override):
    table = read(ARCHIVE / "table.json")
    if override:
        code, period = override
        entry, = [e for e in table["entries"] if e["clk_code"] == code]
        if period == entry["period_ps"]:
            raise ValueError("choose a different period for the retuned control")
        entry["period_ps"] = period
    validate_table(table)
    return table


def bench(name, info, cases):
    """Only the two annotations vary by compile-time corner. The source sees a two-bit code."""
    table = settings(info["retune"])
    clock = (prepare.HERE / "source.sv.in").read_text()
    clock = clock.replace("@REFERENCE_PS@", str(table["reference_ps"]))
    clock = clock.replace("@PERIOD_CODES@", "\n".join(
        f"                2'd{code}: period_ps = {period};"
        for code, period in sorted(validate_table(table).items())))
    source = trial.bench(name, info, clock=clock, setup=prepare.SETUP,
                         annotations=annotations(name, cases), finish=prepare.FINISH)
    if info.get("after_startup"):
        # Continue driving the original stream through the first eight launches.
        # A second run can expose a known wrong bit beyond an initial unknown.
        for match, guarded in (("if (result[j] !==", "if (i >= latency + 8 && result[j] !=="),
                               ("if (i > latency && answers", "if (i > latency + 8 && answers")):
            if source.count(match) != 1:
                raise ValueError("expected one receiver check")
            source = source.replace(match, guarded)
    return source


def annotations(name, cases):
    directives = []
    for tag in cases:
        directives.append(('`elsif' if directives else '`ifdef') + f" CORNER_{tag.upper()}")
        for prefix, scope in (("", "dut"), ("sensor_", "sensor")):
            path = f"../gate/{name}/{prefix}{tag}.sdf"
            directives.append(f'        $sdf_annotate("{path}", {scope}, , , "MAXIMUM");')
    directives += ["`else", '        $fatal(1, "Missing corner");', "`endif"]
    return "\n".join(directives)


def corner(data, tag):
    row, = [c for c in data["corners"] if c["name"] == tag]
    if data["uncertainty_ps"] != 20:
        raise ValueError("expected the archived 20 ps uncertainty")
    return row


def require(path, expected):
    if digest(path) != expected:
        raise ValueError(f"stale input {path}")


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def assemble(name, cases, override=None, after_startup=False):
    sensor = PVT / "taps/gate"
    monitor = read(sensor / "manifest.json")
    if (monitor["launches"] != ["launch"] or monitor["captures"] != ["sample0", "sample1"]
            or monitor["sha256"]["routed.v"] != read(ARCHIVE / "table.json")["sha256"]["sensor_routed.v"]):
        raise ValueError("wrong sensor layout")
    require(ARCHIVE / "table.json", read(ARCHIVE / "manifest.json")["sha256"]["table.json"])
    return stage(name, cases, sensor, controller=prepare.CONTROLLER, table=ARCHIVE / "table.json",
                 info_extra=dict(retune=override, after_startup=after_startup), make_bench=bench)


def binary_vectors(base):
    """Regenerate the custom stimulus without requiring the original CAE build directory."""
    source = ARCHIVES["binary_dot"].parent
    lines = runpy.run_path(str(source / "vectors.py"))["lines"]
    with TemporaryDirectory() as work:
        words = Path(work) / "words.txt"
        words.write_text("\n".join(lines()) + "\n")
        spec, packed = trial.custom.read(base["top"], source / "binary_dot.json", words)
    if spec != base["custom"] or sha256(packed).hexdigest() != base["sha256"][trial.custom.FILE]:
        raise ValueError("binary dot port order or stimulus changed")
    return packed


def check_launch(tag, raw, sdf, info, period, row, table):
    """Include each launch leaf's skew relative to the clock that drives the stream."""
    capture = info["captures"][0]
    clocks = pins.clock_insertions(sdf, [*info["launches"], capture])
    checks = launch.requirements(raw, info["launches"])
    limits = launch.margins(checks, clocks, capture, period, 20, table["jitter_ps"], table["drift_ppm"])
    if (period not in row["grid_ps"] or not limits["passed"]
            or limits["checked_edges"] != 2 * len(info["launches"])):
        raise ValueError(f"{tag}: unsafe launch at {period} ps, check {limits['worst']}")
    return limits


def stage(name, cases, sensor, *, controller, table, info_extra, make_bench, stops=(),
          design="tile_cm3100", control=None):
    """Stage the same datapath, controller and sensor at each characterized point."""
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name):
        raise ValueError("expected a fresh directory name in build/gate")
    libraries = read(HERE.parent / "lib/manifest.json")["corners"]
    if design not in ARCHIVES:
        raise ValueError(f"expected a characterized layout in {sorted(ARCHIVES)}")
    report = HERE.parent / f"datapath/{design}.json"
    static = read(report)["corners"]
    # Legacy two-tap trials intentionally exercise unsafe periods. The four-tap
    # source must have a screened setting for every point that enables launches.
    planned = read(table) if info_extra.get("controller") == "pvt_closedloop" else None
    if planned and (planned["design"] != design or planned["sha256"]["datapath"] != digest(report)):
        raise ValueError("preset table uses a different routed datapath")
    datapath = PVT / "datapath" / design
    extraction = read(datapath.with_suffix(".json"))["sha256"]
    monitor = read(sensor / "manifest.json")
    base = read(ARCHIVES[design] / "manifest.json")
    vectors = binary_vectors(base) if design == "binary_dot" else None
    if not cases or len(set(cases)) != len(cases) or set(cases) - libraries.keys():
        raise ValueError("expected distinct, fully characterized corners")
    for key in ("cells.v", "timing.json", "routed.v"):
        require(sensor / key, monitor["sha256"][key])
    first = datapath / cases[0]
    cells, info = trial.checked_interface(first, base)
    if any(base[key] != value for key, value in info.items()):
        raise ValueError("changed datapath interface")
    info.update(**info_extra, annotation={}, source_sha256={
        k: base["source_sha256"][k] for k in ("routed.v", "routed.spef")})
    files = {"sensor.v": sensor / "routed.v", "routed.v": first / "routed.v",
             "controller.sv": controller, "table.json": table,
             "sensor_manifest.json": sensor / "manifest.json",
             "sensor_timing.json": sensor / "timing.json"}
    timing = dict(uncertainty_ps=20, corners=[])
    # Re-extraction can change the SPEF date. The STA exporter preserves both hashes.
    if extraction.get("archived.spef", extraction["routed.spef"]) != info["source_sha256"]["routed.spef"]:
        raise ValueError("wrong datapath extraction")
    info["source_sha256"]["routed.spef"] = extraction["routed.spef"]
    require(datapath / "routed.spef", extraction["routed.spef"])
    for tag in cases:
        work = datapath / tag
        row = static[tag]
        for file, key in (("raw.sdf", "raw_sdf_sha256"), ("gate.sdf", "sdf_sha256"),
                          ("timing.json", "timing_sha256")):
            require(work / file, row[key])
        lib = libraries[tag]["file"]
        if not monitor["source_sha256"][lib] == libraries[tag]["sha256"] == row["lib_sha256"]:
            raise ValueError(f"{tag} has mismatched sensor and datapath Liberty data")
        info["source_sha256"][lib] = libraries[tag]["sha256"]
        for key in ("routed.v", "cells.v"):
            require(work / key, base["sha256"][key])
        timing["corners"].append(corner(read(work / "timing.json"), tag))
        raw = (work / "raw.sdf").read_text()
        sdf, counts = trial.delays(raw, cells, info["captures"], (work / "cells.v").read_text())
        annotation = read(work / "annotation.json")
        if (sdf != (work / "gate.sdf").read_text()
                or annotation != dict(counts, sdf_sha256=digest(work / "gate.sdf"),
                                      raw_sdf_sha256=digest(work / "raw.sdf"))):
            raise ValueError(f"{tag} changed datapath annotation inventory")
        if planned and tag not in stops:
            period, = [e["period_ps"] for e in planned["entries"] if tag in e["corners"]]
            check_launch(tag, raw, sdf, info, period, row, planned)
        info["annotation"][tag] = annotation
        require(sensor / f"{tag}.sdf", monitor["annotation"][tag]["sdf_sha256"])
        files[f"{tag}.sdf"] = work / "gate.sdf"
        files[f"sensor_{tag}.sdf"] = sensor / f"{tag}.sdf"
        if control is not None:
            files[f"control_{tag}.sdf"] = control / f"{tag}.sdf"
    pins.validate(timing)
    source = make_bench(name, info, cases)
    sources = [first / "cells.v", sensor / "cells.v"]
    if control is not None:
        sources.append(control / "cells.v")
    models = prepare.models(sources)
    out = ROOT / "build/gate" / name
    out.mkdir(parents=True)
    for dst, src in files.items():
        shutil.copyfile(src, out / dst)
    if vectors is not None:
        (out / trial.custom.FILE).write_bytes(vectors)
    (out / "cells.v").write_text(models)
    (out / "gate_tb.sv").write_text(source)
    dump(out / "timing.json", timing)
    dump(out / "pvt_cases.json", cases)
    if stops:
        dump(out / "pvt_stops.json", stops)
    info["sha256"] = {p.name: digest(p) for p in sorted(out.iterdir())}
    dump(out / "manifest.json", info)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("cases", nargs="+")
    parser.add_argument("--after-startup", action="store_true",
                        help="diagnostic only, start the Q check at launch 8")
    parser.add_argument("--retune", type=int, nargs=2, metavar=("CODE", "PS"),
                        help="replace a single source preset for a diagnostic control")
    args = parser.parse_args()
    try:
        print(assemble(args.name, args.cases, args.retune, args.after_startup))
    except (KeyError, OSError, ValueError) as error:
        parser.error(str(error))
