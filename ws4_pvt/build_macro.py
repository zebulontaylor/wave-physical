"""Synthesize, formally prove, route, and abstract the self-tracked ws4_pvt_macro.

Replaces external fast/eval roots and return-to-zero pulse_relay banks in P30 with:
  1. Bank 0: 15 static transparent latches (dlxtp_1) on the proved P30 cut.
  2. Internal alternating-stage matched replica spine + local stacked pulse choppers
     driven from glitch-free gated clk_int (zero external pulse ports).
  3. Bank 1: 3-slot (M = DOT_CYCLES = 3) E1-strobed static capture bank + master-slave
     wslot ring + 1-hot 3:1 mux feeding output capture FFs (dq_*), making every timing
     constraint a one-sided lower bound T >= T_min(PVT) with zero upper bound on T.
"""

import argparse
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import re
import shutil

from surfing.single_rail import map as mapper
from ws4.build import LIB, ROOT, RTL, p30_design_two_bank, run
from ws4_macro.build_macro import expose_pdn_stripes

HERE = Path(__file__).resolve().parent

# Matched alternating-stage replica spine tuned for 48/48 closure across all 16 SKY130 HD
# corners (ff_100C_1v95 .. ss_n40C_1v28) x {0.8x, 1.0x, 1.2x} wire RC under +-5% OCV.
DEFAULT_S0 = (
    "xnor2_1", "a22oi_1", "xnor2_1", "o22ai_1",
    "xnor2_1", "a22oi_1", "xnor2_1", "o22ai_1",
    "xnor2_1", "a22oi_1", "xnor2_1", "o22ai_1",
    "xnor2_1", "a22oi_1", "xnor2_1", "o22ai_1",
)
DEFAULT_S1 = (
    "xnor2_1", "a22oi_1", "xnor2_1", "o22ai_1",
    "xnor2_1", "a22oi_1", "xnor2_1", "o22ai_1",
    "xnor2_1", "a22oi_1", "xnor2_1", "o22ai_1",
    "nand2_1", "nand2_1", "nand2_1", "nand2_1",
    "inv_2", "inv_2",
)

# Cells verified to have transistor SPICE models in surfing/reference cache (plus conb_1 tie).
ALLOWED_CELLS = {
    "a22oi_1", "a22oi_2", "a22oi_4", "and2_1", "and2_2", "and2_4",
    "bufinv_16", "clkbuf_4", "clkdlybuf4s25_1", "clkinv_2", "clkinv_4",
    "conb_1", "dfxtp_1", "dfxtp_2", "dlxtp_1", "dlygate4sd3_1",
    "inv_1", "inv_2", "inv_4", "inv_6", "inv_8",
    "maj3_1", "maj3_2", "maj3_4",
    "nand2_1", "nand2_2", "nand2_4", "nor2_1", "nor2_2", "nor2_4",
    "o22ai_1", "o22ai_2", "o22ai_4",
    "xnor2_1", "xnor2_2", "xnor2_4", "xor2_1", "xor2_2", "xor2_4",
}


def _inv_stage(inst, cell, inp, out, hi, lo):
    full = mapper.PREFIX + cell
    if cell == "xnor2_1":
        return f"  {full} {inst} (.A({inp}), .B({lo}), .Y({out}));"
    if cell == "a22oi_1":
        return f"  {full} {inst} (.A1({inp}), .A2({hi}), .B1({lo}), .B2({lo}), .Y({out}));"
    if cell == "o22ai_1":
        return f"  {full} {inst} (.A1({inp}), .A2({lo}), .B1({hi}), .B2({hi}), .Y({out}));"
    if cell == "nand2_1":
        return f"  {full} {inst} (.A({inp}), .B({hi}), .Y({out}));"
    if cell == "nor2_1":
        return f"  {full} {inst} (.A({inp}), .B({lo}), .Y({out}));"
    if cell in ("inv_1", "inv_2", "inv_4"):
        return f"  {full} {inst} (.A({inp}), .Y({out}));"
    raise ValueError(f"unsupported inverting replica cell: {cell}")


def emit_pvt_region(s0_spine=DEFAULT_S0, s1_spine=DEFAULT_S1):
    """Emit ws4_pvt_region Verilog and combinational-proof Verilog from proved P30."""
    if len(s0_spine) < 2 or len(s0_spine) % 2 != 0:
        raise ValueError(f"s0_spine must have a positive even stage count, got {len(s0_spine)}")
    if len(s1_spine) < 2 or len(s1_spine) % 2 != 0:
        raise ValueError(f"s1_spine must have a positive even stage count, got {len(s1_spine)}")

    d = p30_design_two_bank()
    bank0_relays = [c for c in d["cells"] if c["type"] == mapper.RELAY and c["stage"] == 0]
    bank1_relays = [c for c in d["cells"] if c["type"] == mapper.RELAY and c["stage"] == 1]
    if len(bank0_relays) != 15 or len(bank1_relays) != 10:
        raise ValueError("unexpected P30 relay counts")

    # Map Bank 1 output net name -> output bit index 0..9 in exact P30 output order.
    b1_by_out = {c["pins"]["X"]: c for c in bank1_relays}
    b1_ordered = [b1_by_out[net] for net in d["outputs"]]
    b1_names = {c["name"] for c in bank1_relays}

    # Drop original pulse-distribution clkbuf_4 cells (phase/eval trees).
    pulse_nets = set(d["phases"]) | set(d["evaluates"])
    logic_cells = []
    for c in d["cells"]:
        if c["type"] == "clkbuf_4":
            continue
        if c["type"] == mapper.RELAY:
            continue
        logic_cells.append(c)

    lines = [
        "module ws4_pvt_region(",
        "  input  [15:0] a,",
        "  input  [15:0] w,",
        "  input         spine_in,",
        "  input         rst_drain,",
        "  input  [2:0]  rslot,",
        "  output [9:0]  dot",
        ");",
    ]
    comb_lines = [
        "module ws4_comb_proof(input [15:0] a, input [15:0] w, output [9:0] dot);",
    ]
    for i in range(16):
        lines.append(f"  wire a{i}; assign a{i} = a[{i}];")
        lines.append(f"  wire b{i}; assign b{i} = w[{i}];")
        comb_lines.append(f"  wire a{i}; assign a{i} = a[{i}];")
        comb_lines.append(f"  wire b{i}; assign b{i} = w[{i}];")

    declared = {f"a{i}" for i in range(16)} | {f"b{i}" for i in range(16)}
    comb_decl = set(declared)

    def decl(net, target_lines, target_set):
        if net not in target_set:
            target_lines.append(f"  wire {net};")
            target_set.add(net)

    # 1. Ordinary P30 logic & padding cells (unchanged proved arithmetic).
    for c in logic_cells:
        name, kind, pins = c["name"], c["type"], c["pins"]
        out_net = pins[mapper.output_pin(kind)]
        decl(out_net, lines, declared)
        decl(out_net, comb_lines, comb_decl)
        args = ", ".join(f".{k}({v})" for k, v in pins.items())
        stmt = f"  {mapper.PREFIX}{kind} {name} ({args});"
        lines.append(stmt)
        comb_lines.append(stmt)

    # 2. Constant tie cell for matched inverting replica stages.
    lines.append("  wire rep_hi, rep_lo;")
    lines.append(f"  {mapper.PREFIX}conb_1 rep_tie (.HI(rep_hi), .LO(rep_lo));")

    # 3. Alternating-stage matched replica spine (tap0 = end of s0_spine, tap1 = end of s1_spine).
    total_stages = len(s0_spine) + len(s1_spine)
    for i in range(total_stages):
        lines.append(f"  wire rep_w{i};")
    prev = "spine_in"
    for i, cell in enumerate(list(s0_spine) + list(s1_spine)):
        nxt = f"rep_w{i}"
        lines.append(_inv_stage(f"rep_s{i}", cell, prev, nxt, "rep_hi", "rep_lo"))
        prev = nxt
    wave0 = f"rep_w{len(s0_spine) - 1}"
    wave1 = f"rep_w{total_stages - 1}"

    # 4. Local 3-stage pure stacked pulse chopper at Bank 0: guarantees W_E > dlxtp_1 min_pw
    # across all 16 Liberty corners (including ss_n40C_1v28) + +-5% OCV without overshooting E0.
    lines += [
        "  wire ch0_0, ch0_1, ch0_n, e0_n, e0_d0, e0_d1, e0_d2;",
        _inv_stage("chop0_0", "xnor2_1", wave0,   "ch0_0", "rep_hi", "rep_lo"),
        _inv_stage("chop0_1", "a22oi_1", "ch0_0", "ch0_1", "rep_hi", "rep_lo"),
        _inv_stage("chop0_2", "o22ai_1", "ch0_1", "ch0_n", "rep_hi", "rep_lo"),
        f"  {mapper.PREFIX}nand2_2  chop0_g (.A({wave0}), .B(ch0_n), .Y(e0_n));",
        f"  {mapper.PREFIX}clkinv_4 e0_drv0 (.A(e0_n), .Y(e0_d0));",
        f"  {mapper.PREFIX}clkinv_4 e0_drv1 (.A(e0_n), .Y(e0_d1));",
        f"  {mapper.PREFIX}clkinv_4 e0_drv2 (.A(e0_n), .Y(e0_d2));",
    ]

    # 5. Bank 0: 15 static transparent latches (dlxtp_1) on the exact P30 internal cut.
    for idx, c in enumerate(bank0_relays):
        name, d_net, q_net = c["name"], c["pins"]["D"], c["pins"]["X"]
        decl(q_net, lines, declared)
        decl(q_net, comb_lines, comb_decl)
        drv = f"e0_d{idx // 5}"
        lines.append(f"  {mapper.PREFIX}dlxtp_1 {name} (.D({d_net}), .GATE({drv}), .Q({q_net}));")
        comb_lines.append(f"  assign {q_net} = {d_net};")

    # 6. Local 3-stage pure stacked pulse chopper at Bank 1 + glitch-free master-slave wslot[2:0] ring.
    lines += [
        "  wire ch1_0, ch1_1, ch1_n, e1_n, e1_buf, e1_inv;",
        _inv_stage("chop1_0", "xnor2_1", wave1,   "ch1_0", "rep_hi", "rep_lo"),
        _inv_stage("chop1_1", "a22oi_1", "ch1_0", "ch1_1", "rep_hi", "rep_lo"),
        _inv_stage("chop1_2", "o22ai_1", "ch1_1", "ch1_n", "rep_hi", "rep_lo"),
        f"  {mapper.PREFIX}nand2_2 chop1_g (.A({wave1}), .B(ch1_n), .Y(e1_n));",
        f"  {mapper.PREFIX}inv_4   e1_drv  (.A(e1_n),   .Y(e1_buf));",
        f"  {mapper.PREFIX}inv_2   e1_ninv (.A(e1_buf), .Y(e1_inv));",
        "  wire rst_dn, wm_gate, ws2_n, wm_d0, wm_d1, wm_d2, wm0, wm1, wm2, ws0, ws1, ws2;",
        f"  {mapper.PREFIX}inv_2   wslot_rn  (.A(rst_drain), .Y(rst_dn));",
        f"  {mapper.PREFIX}nand2_2 wslot_mg  (.A(e1_n),   .B(rst_dn), .Y(wm_gate));",
        f"  {mapper.PREFIX}inv_1   wslot_2n  (.A(ws2),    .Y(ws2_n));",
        f"  {mapper.PREFIX}nand2_1 wslot_md0 (.A(rst_dn), .B(ws2_n),  .Y(wm_d0));",
        f"  {mapper.PREFIX}and2_1  wslot_md1 (.A(rst_dn), .B(ws0),    .X(wm_d1));",
        f"  {mapper.PREFIX}and2_1  wslot_md2 (.A(rst_dn), .B(ws1),    .X(wm_d2));",
        f"  {mapper.PREFIX}dlxtp_1 wslot_m0  (.D(wm_d0),  .GATE(wm_gate), .Q(wm0));",
        f"  {mapper.PREFIX}dlxtp_1 wslot_m1  (.D(wm_d1),  .GATE(wm_gate), .Q(wm1));",
        f"  {mapper.PREFIX}dlxtp_1 wslot_m2  (.D(wm_d2),  .GATE(wm_gate), .Q(wm2));",
        f"  {mapper.PREFIX}dlxtp_1 wslot_s0  (.D(wm0),    .GATE(e1_inv),  .Q(ws0));",
        f"  {mapper.PREFIX}dlxtp_1 wslot_s1  (.D(wm1),    .GATE(e1_inv),  .Q(ws1));",
        f"  {mapper.PREFIX}dlxtp_1 wslot_s2  (.D(wm2),    .GATE(e1_inv),  .Q(ws2));",
    ]

    # 7. Bank 1: 3-slot (M = 3) E1-strobed static capture bank + 1-hot 3:1 read mux.
    for m in range(3):
        lines += [
            f"  wire g1_{m}_n, g1_{m}_lo, g1_{m}_hi;",
            f"  {mapper.PREFIX}nand2_2  g1_gate_{m} (.A(e1_buf), .B(ws{m}), .Y(g1_{m}_n));",
            f"  {mapper.PREFIX}clkinv_4 g1_drv_{m}_lo (.A(g1_{m}_n), .Y(g1_{m}_lo));",
            f"  {mapper.PREFIX}clkinv_4 g1_drv_{m}_hi (.A(g1_{m}_n), .Y(g1_{m}_hi));",
        ]

    for bit, c in enumerate(b1_ordered):
        d_net = c["pins"]["D"]
        comb_lines.append(f"  assign dot[{bit}] = {d_net};")
        half = "lo" if bit < 5 else "hi"
        for m in range(3):
            lines.append(f"  wire s{m}_q{bit};")
            lines.append(f"  {mapper.PREFIX}dlxtp_1 slot{m}_b{bit} (.D({d_net}), .GATE(g1_{m}_{half}), .Q(s{m}_q{bit}));")
        lines += [
            f"  wire m01_n{bit}, m2_n{bit};",
            f"  {mapper.PREFIX}a22oi_1 mux_a_{bit} (.A1(s0_q{bit}), .A2(rslot[0]), .B1(s1_q{bit}), .B2(rslot[1]), .Y(m01_n{bit}));",
            f"  {mapper.PREFIX}nand2_1 mux_b_{bit} (.A(s2_q{bit}),  .B(rslot[2]), .Y(m2_n{bit}));",
            f"  {mapper.PREFIX}nand2_1 mux_c_{bit} (.A(m01_n{bit}), .B(m2_n{bit}), .Y(dot[{bit}]));",
        ]

    lines.append("endmodule\n")
    comb_lines.append("endmodule\n")
    meta = dict(
        s0_spine=list(s0_spine),
        s1_spine=list(s1_spine),
        bank0_relays=[c["name"] for c in bank0_relays],
        bank1_d_nets=[c["pins"]["D"] for c in b1_ordered],
    )
    return "\n".join(lines), "\n".join(comb_lines), meta


def prove_comb(folder, lib):
    """Prove the P30 combinational datapath (with Bank 0 latches as wires) equals dot4compact via ABC CEC."""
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
    script = f"""read_verilog -sv ref_dot.sv
synth -top ref_wrap -flatten -noabc
clean
check -assert
write_blif -noalias ref.blif
design -reset
read_liberty -ignore_miss_func "{lib}"
read_verilog comb_proof.v
synth -top ws4_comb_proof -flatten -noabc
clean
check -assert
write_blif -noalias got.blif
"""
    (folder / "prove_comb.ys").write_text(script)
    run(folder, ["yosys", "prove_comb.ys"], "prove_comb.log")
    run(folder, ["yosys-abc", "-c", "cec ref.blif got.blif"], "cec.log")
    if "Networks are equivalent." not in (folder / "cec.log").read_text():
        raise RuntimeError(f"ABC CEC failed in {folder / 'cec.log'}")


def synth_macro(folder, lib, s0_spine=DEFAULT_S0, s1_spine=DEFAULT_S1):
    if folder.exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    folder.mkdir(parents=True)
    region_v, comb_v, meta = emit_pvt_region(s0_spine, s1_spine)
    (folder / "region.v").write_text(region_v)
    (folder / "comb_proof.v").write_text(comb_v)
    (folder / "pvt_meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    prove_comb(folder, lib)

    # Map the small glue logic (16 weight muxes + 3 rslot gates) strictly to cached SPICE cells.
    techmap_v = f"""module \\$_NOT_ (input A, output Y);
  {mapper.PREFIX}inv_1 _TECHMAP_REPLACE_ (.A(A), .Y(Y));
endmodule
module \\$_NAND_ (input A, input B, output Y);
  {mapper.PREFIX}nand2_1 _TECHMAP_REPLACE_ (.A(A), .B(B), .Y(Y));
endmodule
module \\$_AND_ (input A, input B, output Y);
  {mapper.PREFIX}and2_1 _TECHMAP_REPLACE_ (.A(A), .B(B), .X(Y));
endmodule
module \\$_NOR_ (input A, input B, output Y);
  {mapper.PREFIX}nor2_1 _TECHMAP_REPLACE_ (.A(A), .B(B), .Y(Y));
endmodule
module \\$_OR_ (input A, input B, output Y);
  wire _n;
  {mapper.PREFIX}nor2_1 _u0 (.A(A), .B(B), .Y(_n));
  {mapper.PREFIX}inv_1  _u1 (.A(_n), .Y(Y));
endmodule
module \\$_MUX_ (input A, input B, input S, output Y);
  wire _sn, _an;
  {mapper.PREFIX}inv_1   _u0 (.A(S), .Y(_sn));
  {mapper.PREFIX}a22oi_1 _u1 (.A1(A), .A2(_sn), .B1(B), .B2(S), .Y(_an));
  {mapper.PREFIX}inv_2   _u2 (.A(_an), .Y(Y));
endmodule
"""
    (folder / "glue_map.v").write_text(techmap_v)
    script = f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -sv -D WS4_PVT_MAPPED "{RTL / 'ws4_pvt_macro.sv'}" region.v
synth -top ws4_pvt_macro -flatten -noabc
techmap -map glue_map.v
opt_clean
splitnets
clean -purge
delete t:$scopeinfo
check -assert
write_json full.json
"""
    (folder / "map.ys").write_text(script)
    run(folder, ["yosys", "map.ys"], "map.log")

    top = json.loads((folder / "full.json").read_text())["modules"]["ws4_pvt_macro"]
    rename = []
    for i, name in enumerate(top["cells"]):
        if (m := re.fullmatch(r"region\.(\w+)", name)):
            new = f"reg_{m.group(1)}"
        elif (m := re.fullmatch(r"gen_in\[(\d+)\]\.u_aq", name)):
            new = f"aq_{m.group(1)}"
        elif (m := re.fullmatch(r"gen_in\[(\d+)\]\.u_wq", name)):
            new = f"wq_{m.group(1)}"
        elif (m := re.fullmatch(r"gen_out\[(\d+)\]\.u_dq", name)):
            new = f"dq_{m.group(1)}"
        elif (m := re.fullmatch(r"gen_rslot\[(\d+)\]\.u_rs", name)):
            new = f"rslot_{m.group(1)}"
        elif name in ("u_clkinv", "u_clkroot", "u_rst0", "u_rst1", "u_rst2",
                      "u_ra0", "u_ra1", "u_ra2", "u_rstn", "u_enl", "u_cg"):
            new = name
        else:
            new = f"glue_{i}"
        if new != name:
            rename.append(f"rename {name} {new}")
    (folder / "names.ys").write_text(
        "read_json full.json\ncd ws4_pvt_macro\n" + "\n".join(rename)
        + "\nrename -hide w:*\nrename -enumerate\ncd ..\n"
        + "write_verilog -noattr -noexpr mapped.v\nwrite_json mapped.json\n"
    )
    run(folder, ["yosys", "names.ys"], "names.log")

    cells = json.loads((folder / "mapped.json").read_text())["modules"]["ws4_pvt_macro"]["cells"]
    counts = Counter(cell["type"].removeprefix(mapper.PREFIX) for cell in cells.values())
    unknown = set(counts) - ALLOWED_CELLS
    if unknown:
        raise ValueError(f"mapped netlist contains unverified cells: {sorted(unknown)}")
    if any(not n.isidentifier() for n in cells):
        raise ValueError("escaped instance names after macro mapping")
    for prefix, want in (("aq_", 16), ("wq_", 16), ("dq_", 10), ("rslot_", 3)):
        found = sum(1 for n in cells if n.startswith(prefix))
        if found != want:
            raise ValueError(f"{prefix}: expected {want} FFs, found {found}")
    b0 = sum(1 for n, c in cells.items() if n.startswith("reg_l0_") and c["type"] == mapper.PREFIX + "dlxtp_1")
    b1 = sum(1 for n, c in cells.items() if re.fullmatch(r"reg_slot[012]_b\d+", n))
    if b0 != 15 or b1 != 30:
        raise ValueError(f"expected 15 Bank-0 + 30 Bank-1 latches, found {b0} + {b1}")
    print(f"Mapped ws4_pvt_macro: {sum(counts.values())} cells "
          f"(S0={len(s0_spine)} stg, S1={len(s1_spine)} stg, 15 B0 + 30 B1 + 6 wslot + 1 en_l latches, 48 FFs)",
          flush=True)


def route_macro(folder):
    locks = ROOT / "build"
    (locks / "surfing").mkdir(exist_ok=True, parents=True)
    with (locks / "surfing/spice.lock").open("a") as spice, (locks / "route.lock").open("a") as rlock:
        fcntl.flock(spice, fcntl.LOCK_EX)
        fcntl.flock(rlock, fcntl.LOCK_EX)
        shutil.copyfile(HERE / "macro.tcl", folder / "macro.tcl")
        run(folder, [os.environ["OPENROAD"], "-no_init", "-threads", "4", "-exit", "macro.tcl"],
            "openroad.log")
    # Check routed cells stay inside ALLOWED_CELLS (+ tap/fill/decap/diode).
    routed_types = set()
    for line in (folder / "cells.tsv").read_text().splitlines():
        _, master, _ = line.split("\t")
        short = master.removeprefix(mapper.PREFIX)
        if not short.startswith(("tap", "fill", "decap", "diode")):
            routed_types.add(short)
    extra = routed_types - ALLOWED_CELLS
    if extra:
        raise ValueError(f"OpenROAD inserted uncached cell types: {sorted(extra)}")
    # Expose met4 PDN stripes in LEF (same helper as ws4_macro, adapted for ws4_pvt_macro.lef).
    orig = folder / "ws4_pvt_macro.lef"
    alias = folder / "ws4_dot_macro.lef"
    shutil.copyfile(orig, alias)
    expose_pdn_stripes(folder)
    shutil.move(alias, orig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--s0", nargs="+", default=list(DEFAULT_S0))
    parser.add_argument("--s1", nargs="+", default=list(DEFAULT_S1))
    args = parser.parse_args()
    folder = args.out.resolve()
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    synth_macro(folder, lib, s0_spine=tuple(args.s0), s1_spine=tuple(args.s1))
    route_macro(folder)


if __name__ == "__main__":
    main()
