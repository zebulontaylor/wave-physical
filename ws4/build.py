"""Build matched 4×4 weight-stationary arrays with a shared CSA and drain.

The pipe variants share a compact dot graph. The grouped arrays map a
mesh of scalar MACs directly from RTL. Surf uses two P30 relay banks.
"""

import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

from gate import models
from surfing.single_rail import map as mapper, pulse_schedule
from surfing.wires.report import digest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RTL = ROOT.parent / "wave-array/rtl/ws4"
P30_ARCHIVE = ROOT / "surfing/single_rail/evidence/near_ns/short.tar.xz"
COMPACT1 = ROOT / "build/trials/compact1/dot4compact_wave/mapped.json"
RELAY_LEF = ROOT / "surfing/single_rail/pulse_cell/pulse_relay.lef"
LIB = mapper.TT
GROUP = {"group1": 1, "group2": 2, "group4": 4}
DOT_CYCLES = {"surf": 2, "pipe1": 1, "pipe2": 2, "pipe4": 4,
              **{name: 2 * (4 // size) - 1 for name, size in GROUP.items()}}

sys.path.insert(0, str(ROOT / "pareto/pipeline"))
import cuts as pipe_cuts  # noqa: E402


def run(folder, command, log, **env):
    path = folder / log
    with path.open("w") as out:
        result = subprocess.run(command, cwd=folder, stdout=out, stderr=subprocess.STDOUT,
                                env={**os.environ, **env})
    if result.returncode or "Error:" in path.read_text():
        print("\n".join(path.read_text().splitlines()[-15:]))
        raise RuntimeError(f"see {path}, exit {result.returncode}")


def p30_design_two_bank():
    """Extract the frozen proved 2-bank P30 dot4 netlist (15 internal + 10 output relays)."""
    with tarfile.open(P30_ARCHIVE, "r:xz") as tf:
        design = json.loads(tf.extractfile("design.json").read())
    r0 = [c for c in design["cells"] if c["type"] == mapper.RELAY and c["stage"] == 0]
    r1 = [c for c in design["cells"] if c["type"] == mapper.RELAY and c["stage"] == 1]
    if len(r0) != 15 or len(r1) != 10:
        raise ValueError(f"expected 15+10 relays in P30, found {len(r0)}+{len(r1)}")
    return design


def emit_surf_region():
    """Emit full 2-bank P30 ws4_region Verilog (15 internal + 10 output relays)."""
    d = p30_design_two_bank()
    lines = ["module ws4_region(input [15:0] a, w, output [9:0] dot, input fast0, eval0, fast1, eval1);"]
    for i in range(16):
        lines.append(f"  wire a{i}; assign a{i} = a[{i}];")
        lines.append(f"  wire b{i}; assign b{i} = w[{i}];")
    declared = {f"a{i}" for i in range(16)} | {f"b{i}" for i in range(16)} | {"fast0", "eval0", "fast1", "eval1"}
    kinds = set()
    for cell in d["cells"]:
        name, kind, pins = cell["name"], cell["type"], cell["pins"]
        out_pin = mapper.output_pin(kind)
        out_net = pins[out_pin]
        if out_net not in declared:
            lines.append(f"  wire {out_net};")
            declared.add(out_net)
        full_kind = kind if kind == mapper.RELAY else mapper.PREFIX + kind
        if kind != mapper.RELAY:
            kinds.add(full_kind)
        args = ", ".join(f".{k}({v.replace('phase', 'fast')})" for k, v in pins.items())
        lines.append(f"  {full_kind} {name} ({args});")
    for i, net in enumerate(d["outputs"]):
        lines.append(f"  assign dot[{i}] = {net};")
    lines.append("endmodule\n")
    return "\n".join(lines), kinds, d


def emit_pipe_region(cycles):
    """Build an optimal N-cycle registered dot4 region using pareto/pipeline/cuts."""
    data = json.loads(COMPACT1.read_text())
    mod = data["modules"]["dot4compact_wave"]
    if cycles == 1:
        # Keep the graph intact between the array's launch and capture flops.
        mid_count, widths = 0, [64, 40]
    else:
        stages, _, mid_count = pipe_cuts.schedule(mod, cycles)
        # insert() expects a three-character replica prefix on each cell.
        mod["cells"] = {"d00" + k: v for k, v in mod["cells"].items()}
        widths = pipe_cuts.insert(mod, stages, cycles)
    # Strip launch (stage 0) and capture (stage cycles-1) DFFs so ws4_array owns them.
    cells = mod["cells"]
    ports = mod["ports"]
    a_bits = ports["a"]["bits"]
    b_bits = ports["b"]["bits"]
    sum_bits = ports["sum"]["bits"]
    clk_bit, = ports["clk"]["bits"]

    # Map launch FF Q -> input port bit, capture FF D -> output port bit.
    bit_alias = {}
    remove = set()
    for name, cell in cells.items():
        if cell["type"] != pipe_cuts.FF:
            continue
        d_bit, = cell["connections"]["D"]
        q_bit, = cell["connections"]["Q"]
        if d_bit in a_bits or d_bit in b_bits:
            bit_alias[q_bit] = d_bit
            remove.add(name)
        elif q_bit in sum_bits:
            bit_alias[q_bit] = d_bit
            remove.add(name)
    if len(remove) != 32 + 10:
        raise ValueError(f"expected 42 boundary FFs to strip, found {len(remove)}")
    for name in remove:
        del cells[name]

    def resolve(bit):
        while bit in bit_alias:
            bit = bit_alias[bit]
        return bit

    net_name = {clk_bit: "clk"}
    for i, bit in enumerate(a_bits):
        net_name[bit] = f"a[{i}]"
    for i, bit in enumerate(b_bits):
        net_name[bit] = f"w[{i}]"

    def wire_of(bit):
        bit = resolve(bit)
        if bit not in net_name:
            net_name[bit] = f"n{bit}"
        return net_name[bit]

    lines = ["module ws4_region(input [15:0] a, w, output [9:0] dot, input clk);"]
    wires = set()
    body = []
    mid_ffs = 0
    for idx, (_, cell) in enumerate(sorted(cells.items())):
        kind = cell["type"]
        if kind == pipe_cuts.FF:
            mid_ffs += 1
            inst = f"mid_{mid_ffs - 1}"
        else:
            inst = f"g_{idx}"
        args = []
        for pin, (bit,) in sorted(cell["connections"].items()):
            w = wire_of(bit)
            if w.startswith("n"):
                wires.add(w)
            args.append(f".{pin}({w})")
        body.append(f"  {kind} {inst} ({', '.join(args)});")
    for w in sorted(wires):
        lines.append(f"  wire {w};")
    lines.extend(body)
    for i, bit in enumerate(sum_bits):
        lines.append(f"  assign dot[{i}] = {wire_of(bit)};")
    lines.append("endmodule\n")
    if mid_ffs != mid_count:
        raise ValueError(f"midpoint FF mismatch: {mid_ffs} != {mid_count}")
    print(f"pipe{cycles} region: {mid_ffs} midpoint FFs/col, widths={widths}", flush=True)
    return "\n".join(lines), mid_ffs, widths


def check_pipe_ages(src, cycles):
    """Verify every gate combines a single pipeline age and every output has age cycles-1."""
    from graphlib import TopologicalSorter
    cells = []
    for m in re.finditer(r"^\s*(sky130_fd_sc_hd__\w+)\s+(\w+)\s*\(([^;]+)\);", src, re.M):
        kind, name, body = m.groups()
        pins = dict(re.findall(r"\.(\w+)\(([^()]+)\)", body))
        cells.append((kind, name, pins))
    driver = {}
    for kind, name, pins in cells:
        out_p = "Q" if kind.endswith("dfxtp_1") else ("X" if "X" in pins else "Y")
        driver[pins[out_p]] = (kind, name, pins, out_p)
    preds = {name: set() for _, name, _ in cells}
    by_name = {name: (kind, pins, "Q" if kind.endswith("dfxtp_1") else ("X" if "X" in pins else "Y"))
               for kind, name, pins in cells}
    for kind, name, pins in cells:
        out_p = by_name[name][2]
        for p, net in pins.items():
            if p not in (out_p, "CLK") and net in driver:
                preds[name].add(driver[net][1])
    age = {f"{p}[{i}]": 0 for p in ("a", "w") for i in range(16)}
    for name in TopologicalSorter(preds).static_order():
        kind, pins, out_p = by_name[name]
        in_ages = {age[net] for p, net in pins.items() if p not in (out_p, "CLK")}
        if len(in_ages) != 1:
            raise ValueError(f"unaligned pipeline ages at {name}: {in_ages}")
        step = next(iter(in_ages)) + (1 if kind.endswith("dfxtp_1") else 0)
        age[pins[out_p]] = step
    for m in re.finditer(r"assign dot\[(\d+)\] = (\w+);", src):
        bit, net = int(m[1]), m[2]
        if age[net] != cycles - 1:
            raise ValueError(f"dot[{bit}] has age {age[net]}, expected {cycles - 1}")


def prove_region(folder, lib, variant, cycles):
    """Prove ws4_region matches ws4_dot via ABC CEC + topological pipeline age check."""
    src = (folder / "region.v").read_text()
    if variant == "surf":
        comb = "module pulse_relay(input D, E, FAST, output X); assign X = D; endmodule\n" + src
        comb = re.sub(r"module ws4_region\([^)]+\);", "module ws4_region(input [15:0] a, w, output [9:0] dot);", comb)
        for p in ("fast0", "eval0", "fast1", "eval1"):
            comb = comb.replace(p, "1'b0")
    else:
        check_pipe_ages(src, cycles)
        comb = re.sub(
            r"sky130_fd_sc_hd__dfxtp_1\s+\w+\s*\(\.CLK\([^)]+\),\s*\.D\(([^)]+)\),\s*\.Q\(([^)]+)\)\);",
            r"assign \2 = \1;",
            src,
        )
        comb = re.sub(r"module ws4_region\([^)]+\);", "module ws4_region(input [15:0] a, w, output [9:0] dot);", comb)
    (folder / "comb_region.v").write_text(comb)
    # Use the proved compressor reference dot4compact.sv (proved == dot4 by wave-array/formal/compact.py)
    # with its boundary flip-flops turned into wires so ABC CEC proves all 2^32 inputs in <1s.
    ref_sv = (ROOT.parent / "wave-array/rtl/dot4compact.sv").read_text()
    ref_sv = re.sub(
        r"always_ff @\(posedge clk\) begin.*?end",
        "assign a_q = a; assign b_q = b; assign sum = d;",
        ref_sv,
        flags=re.S,
    )
    (folder / "ref_dot.sv").write_text(ref_sv + """
module ref_wrap(input [15:0] a, w, output [9:0] dot);
  dot4compact_wave u(.clk(1'b0), .a(a), .b(w), .sum(dot));
endmodule
""")
    ys = f"""read_verilog -sv ref_dot.sv
synth -top ref_wrap -flatten -noabc
clean
check -assert
write_blif -noalias ref.blif
design -reset
read_liberty -ignore_miss_func "{lib}"
read_verilog -sv comb_region.v
synth -top ws4_region -flatten -noabc
clean
check -assert
write_blif -noalias got.blif
"""
    (folder / "prove.ys").write_text(ys)
    run(folder, ["yosys", "prove.ys"], "prove.log")
    run(folder, ["yosys-abc", "-c", "cec ref.blif got.blif"], "cec.log")
    if "Networks are equivalent." not in (folder / "cec.log").read_text():
        raise RuntimeError(f"ABC CEC failed in {folder / 'cec.log'}")
    print(f"PROVED {variant} ws4_region == dot4compact (ABC CEC + age={cycles - 1})", flush=True)


def synth(folder, variant, lib):
    folder.mkdir(parents=True)
    surf = (variant == "surf")
    cycles = DOT_CYCLES[variant]
    group = GROUP.get(variant, 0)
    meta = dict(variant=variant, dot_cycles=cycles, latency=cycles + 5, pe_group=group)
    defines = region = ""
    if group:
        # The mesh shares activation registers across columns. Map it with
        # the shell so the optimizer can remove unused skew and padding bits.
        meta["groups_per_side"] = 4 // group
    else:
        defines = "-D WS4_MAPPED" + (" -D WS4_SURF" if surf else "")
        region = "region.v"
        if surf:
            circuit, _, _ = emit_surf_region()
            meta["relays_per_col"] = [15, 10]
        else:
            circuit, mid_ffs, widths = emit_pipe_region(cycles)
            meta["midpoint_ffs_per_col"] = mid_ffs
            meta["stage_widths"] = widths
        (folder / region).write_text(circuit)
        prove_region(folder, lib, variant, cycles)
    (folder / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    (folder / "relay.lib").write_text(pulse_schedule._proxy((1.4, 1.4, 3.4), 60))

    script = f"""read_liberty -lib -ignore_miss_func "{lib}"
read_liberty -lib relay.lib
read_verilog -sv {defines} "{RTL / 'ws4_array.sv'}" {region}
chparam -set DOT_CYCLES {cycles} -set PE_GROUP {group} ws4_array
synth -top ws4_array -flatten -noabc
dfflegalize -cell $_DFF_P_ 01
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

    top = json.loads((folder / "full.json").read_text())["modules"]["ws4_array"]
    rename = []
    for i, name in enumerate(top["cells"]):
        m = re.fullmatch(r"gen_col\[([0-3])\]\.region\.(\w+)", name)
        if m:
            col, local = m.groups()
            new = f"col{col}_{local}"
        else:
            new = f"u{i}"
        rename.append(f"rename {name} {new}")
    (folder / "names.ys").write_text(
        "read_json full.json\ncd ws4_array\n" + "\n".join(rename)
        + "\nrename -hide w:*\nrename -enumerate\ncd ..\n"
        + "write_verilog -noattr -noexpr mapped.v\nwrite_json mapped.json\n"
    )
    run(folder, ["yosys", "names.ys"], "names.log")
    cells = json.loads((folder / "mapped.json").read_text())["modules"]["ws4_array"]["cells"]
    counts = Counter(cell["type"] for cell in cells.values())
    if any(not n.isidentifier() for n in cells):
        raise ValueError("escaped instance names after mapping")
    if surf:
        for c in range(4):
            for bank, want in ((0, 15), (1, 10)):
                relays = [n for n, cell in cells.items()
                          if n.startswith(f"col{c}_l{bank}_") and cell["type"] == mapper.RELAY]
                if len(relays) != want:
                    raise ValueError(f"col {c} bank {bank}: expected {want} relays, found {len(relays)}")
    models.generate(lib, set(counts) - {mapper.RELAY})
    ffs = sum(v for k, v in counts.items() if "dfxtp_" in k)
    print(folder, sum(counts.values()), "mapped cells,", ffs, "FFs", flush=True)


def route(folder, flat=False):
    if (folder / "routed.spef").exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    meta = json.loads((folder / "meta.json").read_text())
    flat = flat or "groups_per_side" in meta
    meta["placement"] = "flat" if flat else "column_guides"
    (folder / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    locks = ROOT / "build"
    (locks / "surfing").mkdir(exist_ok=True, parents=True)
    with (locks / "surfing/spice.lock").open("a") as spice, (locks / "route.lock").open("a") as rlock:
        fcntl.flock(spice, fcntl.LOCK_EX)
        fcntl.flock(rlock, fcntl.LOCK_EX)
        shutil.copyfile(HERE / "route.tcl", folder / "route.tcl")
        run(folder, [os.environ["OPENROAD"], "-no_init", "-threads", "4", "-exit", "route.tcl"],
            "openroad.log", RELAY_LEF=str(RELAY_LEF), WS4_FLAT=str(int(flat)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--variants", nargs="+", choices=DOT_CYCLES, default=list(DOT_CYCLES))
    parser.add_argument("--flat", action="store_true",
                        help="use the original ws4_v3 placement without column guides")
    parser.add_argument("--step", choices=["map", "route", "all"], default="all")
    args = parser.parse_args()
    out = args.out.resolve()
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    for variant in args.variants:
        folder = out / "route" / variant
        if args.step in ("map", "all"):
            synth(folder, variant, lib)
        if args.step in ("route", "all"):
            route(folder, args.flat)


if __name__ == "__main__":
    main()
