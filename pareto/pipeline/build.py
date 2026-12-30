#!/usr/bin/env python3
"""Insert a fixed-latency pipeline in four copies of the compact dot product."""

import argparse
from collections import Counter
from graphlib import TopologicalSorter
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from equiv.check import inventory, TT
from equiv.tile import PROOF, RTL, SOURCES
from screen import digest, dump, run
from tile_map import replicate
from cuts import FF, PREFIX, insert, nets, schedule

TOP = "tiledcompact_pipe"
KERNEL = "dot4compact_wave"
TRIALS = ROOT / "build/trials"
DRIVES = {1: FF, 2: PREFIX + "dfxtp_2"}


def check_ages(tile, widths):
    """Every gate must combine one launch age, even on bypass paths."""
    ports = tile["ports"]
    operands = ports["rows"]["bits"] + ports["cols"]["bits"]
    outputs = ports["sums"]["bits"]
    cells = tile["cells"]
    source, sinks = nets(tile)
    preds = {name: set() for name in cells}
    age = dict.fromkeys(operands, -1)
    for bit, loads in sinks.items():
        if bit not in age:
            for name, _ in loads:
                preds[name].add(source[bit])
    histogram = Counter()
    for name in TopologicalSorter(preds).static_order():
        cell = cells[name]
        pins = cell["connections"]
        incoming = {age[bit] for pin, (bit,) in pins.items()
                    if pin != "CLK" and cell["port_directions"][pin] == "input"}
        if len(incoming) != 1:
            raise ValueError(f"unaligned operands at {name}: {incoming}")
        step, = incoming
        if cell["type"] in DRIVES.values():
            if pins["CLK"] != ports["clk"]["bits"]:
                raise ValueError(f"wrong clock at {name}")
            step += 1
            histogram[step] += 1
        elif step < 0:
            raise ValueError(f"unregistered input at {name}")
        q, = [bit for pin, (bit,) in pins.items() if cell["port_directions"][pin] == "output"]
        age[q] = step
    if histogram != Counter(dict(enumerate(widths))):
        raise ValueError("wrong register-bank widths")
    for bit in outputs:
        if age[bit] != len(widths) - 1 or cells[source[bit]]["type"] != FF:
            raise ValueError(f"wrong output age or unregistered output at {bit}")


def prove(folder, tt, widths):
    """Delay only the RTL reference. SAT leaves every launch unconstrained."""
    cycles = len(widths) - 1
    align = f"""
read_verilog -sv <<SV
module {TOP}(input clk, input [31:0] rows, cols, output [39:0] sums);
    wire [39:0] original;
    tiledcompact_wave tile(.clk, .rows, .cols, .sums(original));
    reg [{40 * (cycles - 1) - 1}:0] delay;
    always @(posedge clk) delay <= {{delay, original}};
    assign sums = delay[{40 * (cycles - 1) - 1} -: 40];
endmodule
SV
"""
    script = PROOF.format(sources=" ".join(SOURCES[TOP]), top=TOP, registers=sum(widths),
                          align=align, edges=cycles + 1, steps=cycles + 2)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in SOURCES[TOP]:
            shutil.copyfile(RTL / name, work / name)
        shutil.copyfile(folder / "mapped.v", work / "mapped.v")
        shutil.copyfile(tt, work / "cells.lib")
        (work / "proof.ys").write_text(script)
        run(["yosys", "-e", ".*", "proof.ys"], work, "proof.log")
        for name in ("proof.ys", "proof.log"):
            shutil.copyfile(work / name, folder / name)
        design = json.loads((work / "mapped.json").read_text())
        ports, ff = inventory(design["modules"], TOP)
        expected = {p: ("output" if p == "sums" else "input", w, 0, 0)
                    for p, w in dict(clk=1, rows=32, cols=32, sums=40).items()}
        if ports != expected or len(ff) != sum(widths):
            raise ValueError("wrong interface or register count")
        check_ages(design["modules"][TOP], widths)
        return dict(top=TOP, equivalent=True, yosys=design["creator"], registers=len(ff),
                    mapped_sha256=digest(work / "mapped.v"), cells_sha256=digest(work / "cells.lib"),
                    rtl_sha256={name: digest(work / name) for name in SOURCES[TOP]},
                    proof_sha256=digest(work / "proof.ys"), capture_edge=cycles + 1, output_bits=40)


def build(cycles, template, tt, dest, extra_ps=0, launch_drive=1):
    record = json.loads((template.parent / "route" / KERNEL / "trial.json").read_text())
    hashes = {path.name: digest(path) for path in
              (template / "mapped.json", template / "mapped.v", tt, RTL / "dot4compact.sv")}
    if record["top"] != KERNEL or record["delay_cells"] or any(
            record["sha256"][key] != value for key, value in hashes.items()):
        raise ValueError("kernel, library or RTL does not match the unmodified trial")
    design = json.loads((template / "mapped.json").read_text())
    kernel = design["modules"].pop(KERNEL)
    stages, estimate, mid = schedule(kernel, cycles, extra_ps)
    tile = design["modules"][TOP] = replicate(kernel)
    widths = insert(tile, stages, cycles)
    if launch_drive != 1:
        # Hold the cut fixed when measuring a stronger shared row/column driver.
        inputs = set(tile["ports"]["rows"]["bits"] + tile["ports"]["cols"]["bits"])
        for gate in tile["cells"].values():
            if gate["type"] == FF and gate["connections"]["D"][0] in inputs:
                gate["type"] = DRIVES[launch_drive]
    check_ages(tile, widths)
    if sum(widths[1:-1]) != 4 * mid:
        raise ValueError("actual midpoint inventory differs from the cut objective")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(dest)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        dump(work / "mapped.json", design)
        (work / "map.ys").write_text(f"""read_json mapped.json
hierarchy -check -top {TOP}
check -assert
write_verilog -noattr -noexpr mapped.v
tee -o stats.json stat -json -liberty "{tt}"
""")
        run(["yosys", "map.ys"], work, "yosys.log")
        proof = prove(work, tt, widths)
        area = json.loads((work / "stats.json").read_text())["design"]["area"]
        record = dict(top=TOP, kernel=KERNEL, kernel_sha256=hashes, rtl_equivalence=proof,
                      midpoint_bits=4 * mid, pipeline_cycles=cycles, stage_widths=widths,
                      estimated_stage_ps=estimate, mapped_area_um2=area, logic_stage=stages)
        if extra_ps:
            record["extra_ps"] = extra_ps
        if launch_drive != 1:
            record["launch_drive"] = launch_drive
        dump(work / "tile_map.json", record)
        print(f"K={cycles} widths={widths} registers={sum(widths)} area={area} estimated_ps={estimate}")
        work.rename(dest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("cycles", type=int)
    cli.add_argument("--template", type=Path, default=TRIALS / "compact1" / KERNEL)
    cli.add_argument("--out", type=Path, help="new mapped directory")
    cli.add_argument("--extra-ps", type=int, default=0, help="additional modeled delay budget")
    cli.add_argument("--launch-drive", type=int, choices=DRIVES, default=1)
    args = cli.parse_args()
    if (args.extra_ps or args.launch_drive != 1) and not args.out:
        cli.error("set --out for an alternate cut")
    build(args.cycles, args.template, Path(os.environ["SKY130HD"]).resolve() / TT,
          args.out or TRIALS / f"pipe{args.cycles}" / TOP, args.extra_ps, args.launch_drive)
