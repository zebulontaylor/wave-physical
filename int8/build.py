"""Build both systolic arrays from the same two-bank, proved signed multiplier."""
import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from gate import models
from surfing.single_rail import generic, generic_exhaustive, generic_proof, map as mapper, pulse_schedule
from surfing.wires.report import digest


HERE = Path(__file__).resolve().parent
RTL = HERE.parents[1] / "wave-array/rtl/int8"
RELAY_LEF = HERE.parent / "surfing/single_rail/pulse_cell/pulse_relay.lef"
LIB = mapper.TT


def region(candidate, surf):
    """Replace only the bank crossings and pulse infrastructure for the control."""
    proof = json.loads((candidate / "proof.json").read_text())
    for name in ("mapped.v", "design.json", "interface.json"):
        if proof["sha256"][name] != digest(candidate / name):
            raise ValueError(f"{name} changed since proof")
    if list(proof["rtl_sha256"].values()) != [digest(RTL / "int8_mul.sv")]:
        raise ValueError("signed multiplier RTL changed since proof")
    design = json.loads((candidate / "design.json").read_text())
    if len(generic_proof.check(design)) != 2:
        raise ValueError("expected one internal and one output bank")
    ports = json.loads((candidate / "interface.json").read_text())["ports"]
    if [(p["name"], p["width"], p["signed"]) for p in ports] != [
            ("a", 8, True), ("b", 8, True), ("product", 16, True)]:
        raise ValueError("incorrect signed product interface")
    controls = "fast0, eval0, fast1, eval1" if surf else "clk"
    lines = [f"module int8_region(input [7:0] a,b, output [15:0] product, input {controls});"]
    for p in ports:
        for i, net in enumerate(p["bits"]):
            bus = f"{p['name']}[{i}]"
            lines.append(f"  wire {net};")
            lines.append(f"  assign {net} = {bus};" if p["direction"] == "input"
                         else f"  assign {bus} = {net};")
    kinds = set()
    for cell in design["cells"]:
        name, kind, pins = (cell[k] for k in ("name", "type", "pins"))
        output = pins[mapper.output_pin(kind)]
        if not surf and kind == mapper.BUFFER and not name.startswith("g"):
            continue
        if output not in design["outputs"]:
            lines.append(f"  wire {output};")
        if not surf:
            if kind in mapper.DELAYS:
                lines.append(f"  assign {output} = {pins['A']};")
                continue
            if kind == mapper.RELAY:
                if cell["stage"] == 1:
                    lines.append(f"  assign {output} = {pins['D']};")
                    continue
                kind, pins = "dfxtp_1", dict(D=pins["D"], CLK="clk", Q=output)
        if kind != mapper.RELAY:
            kind = mapper.PREFIX + kind
            kinds.add(kind)
        args = ", ".join(f".{k}({v.replace('phase', 'fast')})" for k, v in pins.items())
        lines.append(f"  {kind} {name} ({args});")
    return "\n".join(lines + ["endmodule", ""]), kinds


def simulation_model(candidate, lib, target):
    """Use a sampled, self-clearing relay only for the zero-delay CAE test."""
    circuit, kinds = region(candidate, True)
    _, cells = models.generate(lib, kinds)
    # Default specify delays here would distort a functional pulse test.
    cells = re.sub(r"    specify\n.*?    endspecify\n", "", cells, flags=re.S)
    target.parent.mkdir(exist_ok=True, parents=True)
    target.write_text("""`define INT8_MAPPED
`define INT8_SURF
`timescale 1ps/1ps
module pulse_relay(input D, E, FAST, output reg X);
    always @(posedge E or negedge FAST) X <= FAST ? D : 1'b0;
endmodule
""" + circuit + cells)


def run(folder, command, log, **env):
    path = folder / log
    with path.open("w") as out:
        result = subprocess.run(command, cwd=folder, stdout=out, stderr=subprocess.STDOUT,
                                env={**os.environ, **env})
    if result.returncode or "Error:" in path.read_text():
        print("\n".join(path.read_text().splitlines()[-12:]))
        raise RuntimeError(f"see {path}, exit {result.returncode}")


def synth(folder, candidate, lib, surf, sliced=False, fast=False):
    folder.mkdir(parents=True)
    circuit, _ = region(candidate, surf)
    (folder / "region.v").write_text(circuit)
    # OpenROAD needs pin directions. Static and pulse timing use separate arcs.
    (folder / "relay.lib").write_text(pulse_schedule._proxy((1.4, 1.4, 3.4), 60))
    defines = "-D INT8_MAPPED" + (" -D INT8_SURF" if surf else "")
    if sliced:
        defines += f' -D INT8_SLICED "{RTL / "int8_sliced.sv"}"'
        (folder / "sliced").touch()
    if fast:
        defines += f' -D INT8_FAST "{RTL / "int8_fast.sv"}"'
        (folder / "fast24").touch()
    # Only use cells with propagation models for the timed CAE regression.
    script = f"""read_liberty -lib -ignore_miss_func "{lib}"
read_liberty -lib relay.lib
read_verilog -sv {defines} "{RTL / 'int8_mul.sv'}" "{RTL / 'int8_array.sv'}" region.v
synth -top int8_array -flatten -noabc
dfflibmap -liberty "{lib}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -dont_use sky130_fd_sc_hd__mux* -liberty "{lib}"
splitnets
clean -purge
delete t:$scopeinfo
check -assert
write_json full.json
"""
    (folder / "map.ys").write_text(script)
    run(folder, ["yosys", "map.ys"], "map.log")
    # Give the stage timing and activity readers plain, stable pin paths.
    top = json.loads((folder / "full.json").read_text())["modules"]["int8_array"]
    rename = []
    for i, (name, cell) in enumerate(top["cells"].items()):
        match = re.fullmatch(r"gen_row\[([01])\]\.gen_col\[([01])\]\.pe\.gen_mapped\.region\.(\w+)", name)
        if match:
            row, col, local = match.groups()
            new = f"pe{2 * int(row) + int(col)}_{local}"
        else:
            new = f"u{i}"
        rename.append(f"rename {name} {new}")
    (folder / "names.ys").write_text("read_json full.json\ncd int8_array\n" +
        "\n".join(rename) + "\nrename -hide w:*\nrename -enumerate\ncd ..\n" +
        "write_verilog -noattr -noexpr mapped.v\nwrite_json mapped.json\n")
    run(folder, ["yosys", "names.ys"], "names.log")
    cells = json.loads((folder / "mapped.json").read_text())["modules"]["int8_array"]["cells"]
    counts = Counter(cell["type"] for cell in cells.values())
    if any(not name.isidentifier() for name in cells):
        raise ValueError("escaped instance names after mapping")
    proof = json.loads((candidate / "proof.json").read_text())
    for pe in range(4):
        for bank, expected in enumerate(proof["relays"]):
            found = [cell["type"] for name, cell in cells.items()
                     if name.startswith(f"pe{pe}_l{bank}_")]
            kind = mapper.RELAY if surf else mapper.PREFIX + "dfxtp_1"
            if found != [kind] * (expected if surf or bank == 0 else 0):
                raise ValueError(f"wrong cut at PE {pe} bank {bank}: {Counter(found)}")
    models.generate(lib, set(counts) - {mapper.RELAY})
    print(folder, sum(counts.values()), "mapped cells", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--step", choices=["kernel", "map", "route", "all"], default="all")
    parser.add_argument("--model", type=Path, help="write a functional CAE single-rail multiplier")
    accumulator = parser.add_mutually_exclusive_group()
    accumulator.add_argument("--sliced", action="store_true", help="use a digit-pipelined 32-bit accumulator")
    accumulator.add_argument("--fast24", action="store_true", help="use a 24-bit accumulator with two-bit digits")
    args = parser.parse_args()
    out = args.out.resolve()
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    if args.step in ("kernel", "all"):
        generic.compile_rtl(out / "mul", [RTL / "int8_mul.sv"], "int8_mul", banks=(2,),
                            lowerings=["abc"], beam=3, shortlist=3, routes=1, feedback=False)
    candidate = out / "mul/physical/attempt_0"
    if args.step in ("kernel", "all"):
        generic_exhaustive.prove(candidate, "ref.blif", "mapped.blif")
    if args.model:
        simulation_model(candidate, lib, args.model)
    for variant in ("surf", "pipe"):
        folder = out / "route" / variant
        if args.step in ("map", "all"):
            synth(folder, candidate, lib, variant == "surf", args.sliced, args.fast24)
        if args.step in ("route", "all"):
            if (folder / "routed.spef").exists():
                raise FileExistsError(f"choose a new build to preserve {folder}")
            # Share the lab's lock order with other SKY130 experiments.
            locks = HERE.parent / "build"
            (locks / "surfing").mkdir(exist_ok=True, parents=True)
            with (locks / "surfing/spice.lock").open("a") as spice, (locks / "route.lock").open("a") as route:
                fcntl.flock(spice, fcntl.LOCK_EX)
                fcntl.flock(route, fcntl.LOCK_EX)
                shutil.copyfile(HERE / "route.tcl", folder / "route.tcl")
                run(folder, [os.environ["OPENROAD"], "-no_init", "-threads", "4", "-exit",
                             "route.tcl"], "openroad.log", RELAY_LEF=str(RELAY_LEF))


if __name__ == "__main__":
    main()
