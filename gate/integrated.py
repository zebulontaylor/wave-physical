"""Check a co-routed wave block and its programmable clock at the selected codes."""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re
import shutil
import sys

from gate import check, launch, programmable, trial
from calibration import autotune
from strobe.integrate.measure import export
from timing.window import solve


def clock_insertions(sdf, names, code):
    """Follow the selected mux input, reversing edge polarity at each mux2i."""
    paths = [check.clock_paths(sdf, falling=falling) for falling in (False, True)]
    selects = re.findall(r"\(INTERCONNECT code\[([0-2])\] (wp_strobe_mux\d+)/S ", sdf)
    if len(selects) != 7 or len({inst for _, inst in selects}) != 7:
        raise ValueError("expected seven distinct strobe selects")
    for bit, inst in selects:
        pin = f"A{(code >> int(bit)) & 1}"
        section, = [s for s in sdf.split("\n (CELL\n") if f"(INSTANCE {inst})" in s]
        arc = re.search(rf"\(IOPATH {pin} ([XY])" + launch.TRIPLET * 2, section)
        if not arc:
            raise ValueError(f"missing selected path at {inst}/{pin}")
        output, rise, fall = arc.groups()
        for tree, value in zip(paths, (rise, fall)):
            tree[inst + "/" + output] = inst + "/" + pin, int(value.replace(".", ""))

    def arrival(inst, initial_edge):
        falling = initial_edge
        dest, total, seen = inst + "/CLK", 0, set()
        while dest != "clk":
            if dest in seen or dest not in paths[falling]:
                raise ValueError(f"missing or repeated clock arc at {dest}")
            seen.add(dest)
            src, delay = paths[falling][dest]
            if dest.endswith("/Y"):
                falling = not falling
            total += delay
            dest = src
        if falling != initial_edge:
            raise ValueError(f"inverted clock at {inst}/CLK")
        return total

    return [{name: arrival(name, edge) for name in names} for edge in (False, True)]


def banks(folder, info):
    """Keep the original data packing and require exactly one added three-bit select."""
    text = (folder / "routed.v").read_text()
    cells = trial.inventory(text)
    spec = info.get("custom")
    if spec:
        module, rest = text.split(");", 1)
        module, ports = re.subn(r"\bcode\s*,", "", module)
        rest, declarations = re.subn(r"^\s*input\s+\[2:0\]\s+code\s*;", "", rest, flags=re.M)
        if ports != 1 or declarations != 1:
            raise ValueError("expected a three-bit code port")
        trial.custom.check_ports(info["top"], spec, module + ");" + rest)
    interface = trial.interface(info["top"], cells, spec)
    if any(info[key] != value for key, value in interface.items()):
        raise ValueError("integrated route changed the data interface")
    vectors = trial.custom.saved(folder, info) if spec else None
    return (len(info["launches"]), 0, len(info["captures"])), vectors


def bench(name, info):
    """Set the code before the first clock and drive halfway after the reference leaf."""
    rows = info["integrated"]["cases"]
    constants = []
    for i, (tag, row) in enumerate(rows.items()):
        constants.append(("`ifdef" if i == 0 else "`elsif") + " CORNER_" + tag.upper())
        constants.append(f"    localparam logic [2:0] Code = 3'd{row['code']};")
        constants.append(f"    localparam int Reference = {info['launches'].index(row['drive_reference'])};")
    constants.append("`endif")
    source = trial.bench(name, info)
    source = source.replace("    logic clk;", "\n".join(constants) + "\n    logic clk;")
    source = source.replace("dut (.clk(clk),", "dut (.clk(clk), .code(Code),")
    source = source.replace("@(posedge capture_clk[0]);", "@(posedge launch_clk[Reference]);")
    monitors = (Path(__file__).parent / "programmed_clock.sv.in").read_text()
    monitors += """    initial begin
        wait (ready);
        @(posedge clk);
        $display("CODE %0d", dut.code);
        if (dut.code !== Code) $fatal(1, "Incorrect strobe code");
        @(dut.code);
        $fatal(1, "Strobe code changed in flight");
    end
"""
    return source.replace("endmodule", monitors + "endmodule")


def validate_route(folder, work, info, tag, code, row):
    """Match the SDF to the extraction and cross-check pin clocks against OpenSTA."""
    raw = work / "raw.sdf"
    clocks = work / "clock.tsv"
    if trial.digest(raw) != row["raw_sdf_sha256"] or trial.digest(clocks) != row["clock_sha256"]:
        raise ValueError(f"{tag}: changed clock or raw SDF")
    cells = trial.inventory((folder / "routed.v").read_text())
    static = {kind for kind, _ in cells.values()}
    static.difference_update(kind for name, (kind, _) in cells.items() if not name.startswith("wp_strobe_mux"))
    sdf, coverage = export(raw.read_text(), cells, info["captures"], (folder / "cells.v").read_text(), static)
    if sha256(sdf.encode()).hexdigest() != row["sdf_sha256"] or coverage != row["annotation"]:
        raise ValueError(f"{tag}: SDF does not match the integrated route")
    names = info["launches"] + info["captures"]
    rising, falling = clock_insertions(sdf, names, code)
    reference = row["drive_reference"].removesuffix("/CLK")
    if reference not in info["launches"]:
        raise ValueError(f"{tag}: drive reference outside launch bank")
    with clocks.open() as stream:
        arrivals = {r["pin"].removesuffix("/CLK"): round(Decimal(r["rise_max_ns"]) * 1000000)
                    for r in csv.DictReader(stream, delimiter="\t")}
    # OpenSTA rounds individual SDF arcs to fs. Clock.tsv rounds the path sum.
    if (arrivals.keys() != rising.keys() or arrivals[reference] != row["drive_clock_fs"]
            or any(abs(arrivals[pin] - value) > 20 for pin, value in rising.items())):
        raise ValueError(f"{tag}: clock tree differs from STA")
    return rising, falling


def check_clock(folder, logs, tag, period, latency, info, clocks, result):
    """Verify the code, SDF, launch aperture and measured pulses after simulation."""
    settings = info["integrated"]
    point = settings["cases"][tag]
    if (latency != 2 or period != point["period_ps"]
            or trial.digest(folder / "integrated.json") != settings["integrated_sha256"]):
        raise ValueError(f"{tag}: changed integrated settings")
    report = check.read(folder / "integrated.json")
    scenario = report["scenarios"][tag]
    code = point["code"]
    if any(point[k] != scenario["point"][k] for k in ("period_ps", "code", "phase_ps")):
        raise ValueError(f"{tag}: selected operating point changed")
    log = (logs / f"{tag}_{period}.log").read_text().splitlines()
    if [line for line in log if line.startswith("CODE ")] != [f"CODE {code}"]:
        raise ValueError(f"{tag}: unexpected code trace")
    row = scenario["codes"][code]
    raw = (folder / tag / "raw.sdf").read_text()
    rising, falling = validate_route(folder, folder / tag, info, tag, code, row)
    if clocks != rising or trial.digest(folder / f"{tag}.sdf") != row["sdf_sha256"]:
        raise ValueError(f"{tag}: changed simulation clock tree")
    if point["drive_clock_fs"] != rising[point["drive_reference"]]:
        raise ValueError(f"{tag}: incorrect drive reference")
    u = report["uncertainty_ps"]
    widths = programmable.pulse_checks(raw, info, period, u, rising, falling)
    margins = launch.margins(launch.requirements(raw, info["launches"]), rising,
                             point["drive_reference"], period, u, 0, 0)
    if not margins["passed"]:
        raise ValueError(f"{tag}: input setup or hold fails")
    result["launch"] = margins
    programmable.verify_pulses(logs, tag, period, info, clocks, result, point, check.FIRST_SOURCE_FS, widths)


def prepare(source, name, report_path, corners=()):
    """Stage the exact code-specific SDF for each selected corner."""
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name):
        raise ValueError("expected a single trial directory name")
    info = check.read(source / "manifest.json")
    report = check.read(report_path)
    top = info["top"]
    route = report_path.parent / "route" / top
    if (report["integrated"] is not True or report["top"] != top or info["words"] != 10000
            or info["middles"] or report["route"] != dict(routed=1, drc=0, antenna=0)):
        raise ValueError("expected a clean integrated wave route and matching preflight")
    hashes = report["sha256"]
    if trial.digest(trial.ROOT / info["route"] / "trial.json") != hashes["trial.json"]:
        raise ValueError("integrated report refers to a different preflight")
    for filename in ("routed.v", "cells.v", "routed.spef"):
        if trial.digest(route / filename) != hashes[filename]:
            raise ValueError(f"changed integrated {filename}")
    points = programmable.selected(report, corners)
    settings = dict(integrated_sha256=trial.digest(report_path),
                    preflight_sha256=trial.digest(source / "manifest.json"), cases={})
    info["integrated"] = settings
    vectors_hash = info["sha256"].get("vectors.hex")
    info["sha256"] = {f: hashes[f] for f in ("routed.v", "cells.v")}
    info["annotation"] = {}
    out = trial.ROOT / "build/gate" / name
    out.mkdir(parents=True)
    for filename in ("routed.v", "cells.v"):
        shutil.copyfile(route / filename, out / filename)
    if "custom" in info:
        shutil.copyfile(source / "vectors.hex", out / "vectors.hex")
        info["sha256"]["vectors.hex"] = vectors_hash
    banks(out, info)
    shutil.copyfile(report_path, out / "integrated.json")
    cases, timing = [], dict(uncertainty_ps=report["uncertainty_ps"], corners=[])
    for tag, point in points.items():
        code, period = point["code"], point["period_ps"]
        if code is None or code > 7:
            raise ValueError(f"{tag}: expected a three-bit strobe code")
        scenario = report["scenarios"][tag]
        row = scenario["codes"][code]
        if row["code"] != code or row["point"] != scenario["point"] or not row["point"]["passed"]:
            raise ValueError(f"{tag}: invalid integrated operating point")
        work = route / autotune.CORNERS[tag] / str(code)
        rising, falling = validate_route(out, work, info, tag, code, row)
        raw = (work / "raw.sdf").read_text()
        u = timing["uncertainty_ps"]
        programmable.pulse_checks(raw, info, period, u, rising, falling)
        measured = check.read(work / "timing.json")
        if "timing_sha256" in row and trial.digest(work / "timing.json") != row["timing_sha256"]:
            raise ValueError(f"{tag}: changed endpoint timing")
        if measured["uncertainty_ps"] != u or not solve(measured, 2, 0, period)["feasible"]:
            raise ValueError(f"{tag}: integrated timing fails")
        timing["corners"].extend(measured["corners"])
        reference = row["drive_reference"].removesuffix("/CLK")
        settings["cases"][tag] = dict(point, drive_reference=reference, drive_clock_fs=rising[reference])
        info["annotation"][tag] = dict(row["annotation"], sdf_sha256=row["sdf_sha256"],
                                        raw_sdf_sha256=row["raw_sdf_sha256"])
        cases.append([tag, period, 2])
        (out / tag).mkdir()
        for filename in ("raw.sdf", "clock.tsv"):
            shutil.copyfile(work / filename, out / tag / filename)
        shutil.copyfile(work / "routed.sdf", out / f"{tag}.sdf")
    trial.dump(out / "timing.json", timing)
    trial.dump(out / "cases.json", cases)
    (out / "gate_tb.sv").write_text(bench(name, info))
    for filename in ("timing.json", "gate_tb.sv"):
        info["sha256"][filename] = trial.digest(out / filename)
    trial.dump(out / "manifest.json", info)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preflight", type=Path)
    parser.add_argument("name", help="fresh trial name under build/gate")
    parser.add_argument("report", type=Path, help="integrated.json beside the joint route")
    parser.add_argument("--corner", choices=autotune.CORNERS, action="append")
    parser.add_argument("--run", action="store_true", help="launch the CAE VCS regression")
    args = parser.parse_args()
    try:
        out = prepare(args.preflight, args.name, args.report, args.corner)
        print(out, flush=True)
        return programmable.run(out, model="integrated") if args.run else 0
    except (OSError, KeyError, TypeError, ValueError, IndexError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
