"""Route the programmable strobe once and time all eight settings at three corners."""

import argparse
import csv
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from strobe.check import HERE, PORTS, check, source_widths

ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "scripts"))
from gate import trial
from pulse import check_pulses
from screen import CORNERS, PREFIX, check_annotation, digest, dump, run

TOP = "wave_strobe"
SOURCE = HERE / f"{TOP}.v"


def models(cells):
    # Select is static during each timed burst. Retain the S wires and
    # annotate both selectable data paths, including the inverting stages.
    models = ["`timescale 1ps/1fs"]
    for kind in sorted({kind for kind, _ in cells.values()}):
        if kind in (PREFIX + "clkbuf_1", PREFIX + "clkbuf_4"):
            models.append(f"""module {kind}(input A, output X);
    assign X = A;
    specify
        (A => X) = (1, 1);
    endspecify
endmodule""")
        elif kind in (PREFIX + "mux2i_1", PREFIX + "mux2_1"):
            pin, invert = ("Y", "~") if kind.endswith("mux2i_1") else ("X", "")
            models.append(f"""module {kind}(input A0, A1, S, output {pin});
    assign {pin} = {invert}(S ? A1 : A0);
    specify
        (A0 => {pin}) = (1, 1);
        (A1 => {pin}) = (1, 1);
    endspecify
endmodule""")
        else:
            raise ValueError(f"unexpected cell {kind}")
    return "\n\n".join(models) + "\n"


def export(path, cells, model):
    raw = path.read_text()
    sdf, count = re.subn(r"^    \(IOPATH S [XY] .*\n", "", raw, flags=re.M)
    if count != 2 * sum("mux2" in kind for kind, _ in cells.values()):
        raise ValueError("missing mux select arcs")
    # OpenSTA exports a separate INTERCONNECT to each top-level output.
    # Check these links as well as the internal pin-to-pin wires.
    internal = sdf
    for port in PORTS:
        internal, n = re.subn(rf"^    \(INTERCONNECT {port}/X {port}_clk .*\n", "", internal, flags=re.M)
        if n != 1:
            raise ValueError(f"expected one wire to {port}_clk")
    checked, info = trial.delays(internal, cells, [], model)
    if checked != internal:
        raise ValueError("unexpected SDF edit")
    info["wires"] += len(PORTS)
    path.write_text(sdf)
    return info


def read_codes(work, tag):
    rows = [dict(code=code) for code in range(8)]
    with (work / f"{tag}.tsv").open() as stream:
        for item in csv.DictReader(stream, delimiter=" "):
            code = int(item.pop("code"))
            port = item.pop("port").removesuffix("_clk")
            row = rows[code]
            if port not in PORTS or f"{port}_rise_ps" in row:
                raise ValueError(f"{tag} code {code}: duplicate or unknown output")
            for key, value in item.items():
                # STA reports the falling arrival relative to the preceding
                # rising edge of the 10 ns reference clock.
                offset = 5000 if key == "fall_ps" else 0
                row[f"{port}_{key}"] = round(float(value) - offset)
            pulse = work / f"{tag}_{code}_{port}_clk.rpt"
            check_pulses(pulse, {"receiver/CLK"}, 0)
            for line in pulse.read_text().strip().splitlines()[3:]:
                _, polarity, width, *_ = line.split()
                row[f"{port}_min_{polarity[1:-1]}_ps"] = math.ceil(float(width) * 1000)
    for row in rows:
        row["phase_ps"] = row["capture_rise_ps"] - row["launch_rise_ps"]
        row["min_high_ps"], row["min_low_ps"] = source_widths(row)
    return rows


def characterize(work):
    pdk = Path(os.environ["SKY130HD"]).resolve()
    libs = [pdk / f"{PREFIX}{corner}.lib" for corner in CORNERS]
    inputs = [SOURCE, HERE / "measure.tcl", HERE / "sink.v", HERE / "route.tcl", *libs]
    hashes = {p.name: digest(p) for p in inputs}
    if digest(work / "mapped.v") != hashes[SOURCE.name]:
        raise ValueError("mapped.v differs from source")
    log = (work / "openroad.log").read_text()
    if "ROUTE routed=1 drc=0 antenna=0" not in log:
        raise ValueError("routing failed")
    area, = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.M)
    cells = trial.inventory((work / "routed.v").read_text())
    if cells != trial.inventory(SOURCE.read_text()):
        raise ValueError("route changed the clock network")
    model = models(cells)
    (work / "cells.v").write_text(model)
    corners = {}
    for lib, corner in zip(libs, CORNERS, strict=True):
        tag = corner[:2]
        run(["sta", "-no_init", "-exit", str(HERE / "measure.tcl")], work, f"{tag}.log",
            LIB=str(lib), TAG=tag, SINK=str(HERE / "sink.v"))
        check_annotation(work / "parasitics.rpt")
        if ("Warning:" in (work / f"{tag}.log").read_text() or
                (work / "limits.rpt").read_text().strip()):
            raise ValueError(f"{tag}: inspect STA warnings or electrical limits")
        annotation = export(work / f"{tag}.sdf", cells, model)
        corners[tag] = dict(library=corner, codes=read_codes(work, tag),
                            annotation=annotation, unannotated_drivers=0,
                            partially_annotated_drivers=0, slew_or_cap_violations=0)
    for p in inputs:
        if hashes[p.name] != digest(p):
            raise ValueError(f"changed during run: {p}")
    for name in ("mapped.v", "routed.v", "routed.spef", "cells.v", "tt.sdf", "ff.sdf", "ss.sdf"):
        hashes[name] = digest(work / name)
    tools = dict(openroad=log.splitlines()[0].strip(),
                 sta=(work / "tt.log").read_text().split(" Copyright")[0])
    result = dict(top=TOP, tools=tools, input_slew_ps=100, load_ff=10, area_um2=float(area),
                  cells=len(cells), route=dict(routed=1, drc=0, antenna=0),
                  sha256=hashes, corners=corners)
    check(result)
    dump(work / "results.json", result)
    print(work / "results.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="fresh directory under build/strobe")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.name):
        parser.error("use a name containing letters, digits, '_' or '-'")
    work = ROOT / "build/strobe" / args.name
    work.mkdir(parents=True)
    shutil.copyfile(SOURCE, work / "mapped.v")
    with (work / "openroad.log").open("w") as log:
        proc = subprocess.run(["flock", "/tmp/wavepipe-physical.lock",
                               os.environ.get("OPENROAD", "openroad"), "-no_init", "-exit",
                               "-threads", "4", str(HERE / "route.tcl")],
                              cwd=work, stdout=log, stderr=subprocess.STDOUT)
    if proc.returncode:
        print(f"Inspect {log.name}", file=sys.stderr)
        sys.exit(proc.returncode)
    characterize(work)


if __name__ == "__main__":
    main()
