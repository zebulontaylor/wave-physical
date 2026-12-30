"""Synthesize, formally prove, route, and abstract ws4_m2_dot, ws4_m2_gen, and 4-macro ws4_m2_cluster.

The fast 4x4 variant in fast.py adds two registered cuts before E0 and a
shell register after the slot mux. The default v4 design uses these changes
relative to the standalone ws4_pvt_macro (v6).
  1. Shared replica spine + 1-bit wtog/rtog generator (ws4_m2_gen) placed at the center
     of a 4-macro (or 8-macro) row, distributing 50%-duty wave0/wave1 edges + slow 1-bit
     wtog/rtog pointers (4 wires total; narrow E0/E1 pulses stay local inside each dot).
  2. M = 2 static capture bank (20x dlxtp_1 + 2:1 mux) at DOT_CYCLES = 3 -> ~2:1 wide
     frequency capture band [T_lo(PVT), E1_open(PVT)] across all 16 corners & between corners.
  3. Drops redundant output dq_* FFs (-200.2 um^2/dot, -10 FFs off macro clk_root); static
     Bank 1 latches drive downstream CSA/pair-add directly through the 2:1 mux.
  4. Shared w_load inverter in the weight shift mux (-56.3 um^2/dot vs per-bit techmap).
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
from ws4_pvt.build_macro import ALLOWED_CELLS, _inv_stage, prove_comb

HERE = Path(__file__).resolve().parent

# Tuned replica spine for 48/48 OCV closure across all 16 SKY130 HD corners x {0.8, 1.0, 1.2} RC:
# S0 = 16 stacked stages; S1 = 12 stacked + 6 nand2_1 (34 stages total).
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
    "nand2_1", "nand2_1",
)


def emit_gen_core(s0_spine=DEFAULT_S0, s1_spine=DEFAULT_S1, pointer=("xnor2_1", "a22oi_1")):
    """Emit ws4_m2_gen_core Verilog (replica spine + balanced wave0/wave1 drivers + 1-bit wtog)."""
    if len(s0_spine) < 2 or len(s0_spine) % 2 != 0:
        raise ValueError(f"s0_spine must have a positive even stage count, got {len(s0_spine)}")
    if len(s1_spine) < 2 or len(s1_spine) % 2 != 0:
        raise ValueError(f"s1_spine must have a positive even stage count, got {len(s1_spine)}")

    total = len(s0_spine) + len(s1_spine)
    lines = [
        "module ws4_m2_gen_core(",
        "  input  spine_in,",
        "  input  rst_drain,",
        "  output wave0,",
        "  output wave1,",
        "  output wtog",
        ");",
        "  wire rep_hi, rep_lo;",
        f"  {mapper.PREFIX}conb_1 rep_tie (.HI(rep_hi), .LO(rep_lo));",
    ]
    for i in range(total):
        lines.append(f"  wire rep_w{i};")
    prev = "spine_in"
    for i, cell in enumerate(list(s0_spine) + list(s1_spine)):
        nxt = f"rep_w{i}"
        lines.append(_inv_stage(f"rep_s{i}", cell, prev, nxt, "rep_hi", "rep_lo"))
        prev = nxt
    tap0 = f"rep_w{len(s0_spine) - 1}"
    tap1 = f"rep_w{total - 1}"

    # Matched even-stage inverting output drivers for wave0 and wave1 (P/N skew cancels!).
    lines += [
        "  wire w0_n, w1_n;",
        f"  {mapper.PREFIX}clkinv_4 drv_w0a (.A({tap0}), .Y(w0_n));",
        f"  {mapper.PREFIX}clkinv_4 drv_w0b (.A(w0_n),   .Y(wave0));",
        f"  {mapper.PREFIX}clkinv_4 drv_w1a (.A({tap1}), .Y(w1_n));",
        f"  {mapper.PREFIX}clkinv_4 drv_w1b (.A(w1_n),   .Y(wave1));",
    ]

    # Local 3-stage stacked E1_gen chopper tapped directly from wave1 (after drv_w1a/b load!)
    # The two-stage delay keeps wtog stable while the E1 gates are active.
    lines += [
        "  wire chg_0, chg_1, chg_n, eg_n, eg_buf, eg_inv;",
        _inv_stage("chopg_0", "xnor2_1", "wave1", "chg_0", "rep_hi", "rep_lo"),
        _inv_stage("chopg_1", "a22oi_1", "chg_0", "chg_1", "rep_hi", "rep_lo"),
        _inv_stage("chopg_2", "o22ai_1", "chg_1", "chg_n", "rep_hi", "rep_lo"),
        f"  {mapper.PREFIX}nand2_2 chopg_g (.A(wave1),   .B(chg_n), .Y(eg_n));",
        f"  {mapper.PREFIX}inv_4   eg_drv  (.A(eg_n),    .Y(eg_buf));",
        f"  {mapper.PREFIX}inv_2   eg_ninv (.A(eg_buf),  .Y(eg_inv));",
        "  wire rst_dn, wm_gate, ws_n, wm_d, wm_q, ws_q, wt_d0, wt_d1, wt_n;",
        f"  {mapper.PREFIX}inv_2   wtog_rn  (.A(rst_drain), .Y(rst_dn));",
        f"  {mapper.PREFIX}nand2_2 wtog_mg  (.A(eg_n),      .B(rst_dn), .Y(wm_gate));",
        f"  {mapper.PREFIX}inv_1   wtog_sn  (.A(ws_q),      .Y(ws_n));",
        f"  {mapper.PREFIX}and2_1  wtog_md  (.A(rst_dn),    .B(ws_n),   .X(wm_d));",
        f"  {mapper.PREFIX}dlxtp_1 wtog_m   (.D(wm_d),      .GATE(wm_gate), .Q(wm_q));",
        f"  {mapper.PREFIX}dlxtp_1 wtog_s   (.D(wm_q),      .GATE(eg_inv),  .Q(ws_q));",
        _inv_stage("wtog_d0", pointer[0], "ws_q",  "wt_d0", "rep_hi", "rep_lo"),
        _inv_stage("wtog_d1", pointer[1], "wt_d0", "wt_d1", "rep_hi", "rep_lo"),
        f"  {mapper.PREFIX}inv_2   wtog_o0  (.A(wt_d1),     .Y(wt_n));",
        f"  {mapper.PREFIX}inv_4   wtog_o1  (.A(wt_n),      .Y(wtog));",
        "endmodule\n",
    ]
    return "\n".join(lines)


def emit_dot_region(design=None):
    """Emit the selected dot graph with local pulse generators and a two-slot output bank."""
    d = design or p30_design_two_bank()
    bank0_relays = [c for c in d["cells"] if c["type"] == mapper.RELAY and c["stage"] == 0]
    bank1_relays = [c for c in d["cells"] if c["type"] == mapper.RELAY and c["stage"] == 1]
    e0_width = 16 if d.get("tree") else 15
    if len(bank0_relays) != e0_width or len(bank1_relays) != 10:
        raise ValueError("unexpected P30 relay counts")

    b1_by_out = {c["pins"]["X"]: c for c in bank1_relays}
    b1_ordered = [b1_by_out[net] for net in d["outputs"]]
    logic_cells = [c for c in d["cells"] if c["type"] not in ("clkbuf_4", mapper.RELAY)]

    lines = [
        "module ws4_m2_dot_region(",
        "  input  [15:0] a,",
        "  input  [15:0] w,",
        "  input         wave0,",
        "  input         wave1,",
        "  input         wtog,",
        "  input         rtog,",
        "  output [9:0]  dot",
        ");",
    ]
    comb_lines = ["module ws4_comb_proof(input [15:0] a, input [15:0] w, output [9:0] dot);"]
    if design:
        lines.insert(1, "  input clk,")
    for i in range(16):
        lines.append(f"  wire a{i}; assign a{i} = a[{i}];")
        lines.append(f"  wire b{i}; assign b{i} = w[{i}];")
        comb_lines.append(f"  wire a{i}; assign a{i} = a[{i}];")
        comb_lines.append(f"  wire b{i}; assign b{i} = w[{i}];")

    declared = {f"a{i}" for i in range(16)} | {f"b{i}" for i in range(16)}
    comb_decl = set(declared)

    def decl(net, tlines, tset):
        if net not in tset:
            tlines.append(f"  wire {net};")
            tset.add(net)

    for c in logic_cells:
        name, kind, pins = c["name"], c["type"], c["pins"]
        out_net = pins["Q"] if kind == "dfxtp_1" else pins[mapper.output_pin(kind)]
        decl(out_net, lines, declared)
        decl(out_net, comb_lines, comb_decl)
        args = ", ".join(f".{k}({v})" for k, v in pins.items())
        stmt = f"  {mapper.PREFIX}{kind} {name} ({args});"
        lines.append(stmt)
        if kind == "dfxtp_1":
            comb_lines.append(f"  assign {out_net} = {pins['D']};")
        else:
            comb_lines.append(stmt)

    # Local tie cell for the two 3-stage stacked pulse choppers (narrow pulses stay strictly inside dot).
    lines += [
        "  wire rep_hi, rep_lo;",
        f"  {mapper.PREFIX}conb_1 rep_tie (.HI(rep_hi), .LO(rep_lo));",
        "  wire ch0_0, ch0_1, ch0_n, e0_n, e0_d0, e0_d1, e0_d2;",
        _inv_stage("chop0_0", "xnor2_1", "wave0", "ch0_0", "rep_hi", "rep_lo"),
        _inv_stage("chop0_1", "a22oi_1", "ch0_0", "ch0_1", "rep_hi", "rep_lo"),
        _inv_stage("chop0_2", "o22ai_1", "ch0_1", "ch0_n", "rep_hi", "rep_lo"),
        # E0 must drive three inverters before the delayed input ends the pulse.
        f"  {mapper.PREFIX}nand2_{4 if design else 2}  chop0_g (.A(wave0), .B(ch0_n), .Y(e0_n));",
        f"  {mapper.PREFIX}clkinv_4 e0_drv0 (.A(e0_n),  .Y(e0_d0));",
        f"  {mapper.PREFIX}clkinv_4 e0_drv1 (.A(e0_n),  .Y(e0_d1));",
        f"  {mapper.PREFIX}clkinv_4 e0_drv2 (.A(e0_n),  .Y(e0_d2));",
    ]

    if "taps" in d:
        from ws4_m2.pulse_front import emit
        emit(d, lines, comb_lines, decl, declared, comb_decl)

    for idx, c in enumerate(bank0_relays):
        name, d_net, q_net = c["name"], c["pins"]["D"], c["pins"]["X"]
        decl(q_net, lines, declared)
        decl(q_net, comb_lines, comb_decl)
        lines.append(f"  {mapper.PREFIX}dlxtp_1 {name} (.D({d_net}), .GATE(e0_d{min(2, idx // 5)}), .Q({q_net}));")
        comb_lines.append(f"  assign {q_net} = {d_net};")

    # Local Bank 1 chopper + 2-slot gating from shared 1-bit wtog + 2:1 mux from shared 1-bit rtog.
    lines += [
        "  wire ch1_0, ch1_1, ch1_n, e1_n, e1_buf, wtog_n, rtog_n;",
        _inv_stage("chop1_0", "xnor2_1", "wave1", "ch1_0", "rep_hi", "rep_lo"),
        _inv_stage("chop1_1", "a22oi_1", "ch1_0", "ch1_1", "rep_hi", "rep_lo"),
        _inv_stage("chop1_2", "o22ai_1", "ch1_1", "ch1_n", "rep_hi", "rep_lo"),
        f"  {mapper.PREFIX}nand2_2  chop1_g (.A(wave1), .B(ch1_n), .Y(e1_n));",
        f"  {mapper.PREFIX}inv_4    e1_drv  (.A(e1_n),  .Y(e1_buf));",
        f"  {mapper.PREFIX}inv_1    wt_inv  (.A(wtog),  .Y(wtog_n));",
        f"  {mapper.PREFIX}inv_2    rt_inv  (.A(rtog),  .Y(rtog_n));",
        "  wire g1_0_n, g1_0_lo, g1_0_hi, g1_1_n, g1_1_lo, g1_1_hi;",
        f"  {mapper.PREFIX}nand2_2  g1_gate_0   (.A(e1_buf), .B(wtog_n), .Y(g1_0_n));",
        f"  {mapper.PREFIX}clkinv_4 g1_drv_0_lo (.A(g1_0_n), .Y(g1_0_lo));",
        f"  {mapper.PREFIX}clkinv_4 g1_drv_0_hi (.A(g1_0_n), .Y(g1_0_hi));",
        f"  {mapper.PREFIX}nand2_2  g1_gate_1   (.A(e1_buf), .B(wtog),   .Y(g1_1_n));",
        f"  {mapper.PREFIX}clkinv_4 g1_drv_1_lo (.A(g1_1_n), .Y(g1_1_lo));",
        f"  {mapper.PREFIX}clkinv_4 g1_drv_1_hi (.A(g1_1_n), .Y(g1_1_hi));",
    ]

    for bit, c in enumerate(b1_ordered):
        d_net = c["pins"]["D"]
        comb_lines.append(f"  assign dot[{bit}] = {d_net};")
        half = "lo" if bit < 5 else "hi"
        lines += [
            f"  wire s0_q{bit}, s1_q{bit}, mux_n{bit};",
            f"  {mapper.PREFIX}dlxtp_1 slot0_b{bit} (.D({d_net}), .GATE(g1_0_{half}), .Q(s0_q{bit}));",
            f"  {mapper.PREFIX}dlxtp_1 slot1_b{bit} (.D({d_net}), .GATE(g1_1_{half}), .Q(s1_q{bit}));",
            f"  {mapper.PREFIX}a22oi_1 mux_a_{bit}  (.A1(s0_q{bit}), .A2(rtog_n), .B1(s1_q{bit}), .B2(rtog), .Y(mux_n{bit}));",
            f"  {mapper.PREFIX}inv_2   mux_i_{bit}  (.A(mux_n{bit}), .Y(dot[{bit}]));",
        ]

    lines.append("endmodule\n")
    comb_lines.append("endmodule\n")
    return "\n".join(lines), "\n".join(comb_lines)


def _check_cells(folder, top_name):
    cells = json.loads((folder / "mapped.json").read_text())["modules"][top_name]["cells"]
    counts = Counter(c["type"].removeprefix(mapper.PREFIX) for c in cells.values())
    unknown = set(counts) - ALLOWED_CELLS
    if unknown:
        raise ValueError(f"{top_name} contains unverified cells: {sorted(unknown)}")
    if any(not n.isidentifier() for n in cells):
        raise ValueError(f"{top_name} has escaped instance names")
    return sum(counts.values()), counts


def _route_with_lock(folder, tcl_name, lef_name, env_extra=None):
    locks = ROOT / "build"
    (locks / "surfing").mkdir(exist_ok=True, parents=True)
    with (locks / "surfing/spice.lock").open("a") as spice, (locks / "route.lock").open("a") as rlock:
        fcntl.flock(spice, fcntl.LOCK_EX)
        fcntl.flock(rlock, fcntl.LOCK_EX)
        shutil.copyfile(HERE / tcl_name, folder / tcl_name)
        run(folder, [os.environ["OPENROAD"], "-no_init", "-threads", "4", "-exit", tcl_name],
            "openroad.log", **(env_extra or {}))
    if lef_name:
        orig = folder / lef_name
        alias = folder / "ws4_dot_macro.lef"
        shutil.copyfile(orig, alias)
        expose_pdn_stripes(folder)
        shutil.move(alias, orig)


def build_gen(folder, lib, s0_spine=DEFAULT_S0, s1_spine=DEFAULT_S1, pointer=("xnor2_1", "a22oi_1"), *, fast=False):
    folder = Path(folder).resolve()
    if folder.exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    folder.mkdir(parents=True)
    (folder / "gen_core.v").write_text(emit_gen_core(s0_spine, s1_spine, pointer))
    (folder / "gen_meta.json").write_text(json.dumps(dict(s0_spine=list(s0_spine), s1_spine=list(s1_spine), pointer=pointer), indent=2) + "\n")
    (folder / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -sv {"-D WS4_M2_FAST" if fast else ""} -D WS4_M2_GEN_MAPPED "{RTL / 'ws4_m2_macro.sv'}" gen_core.v
synth -top ws4_m2_gen -flatten -noabc
splitnets
clean -purge
delete t:$scopeinfo
check -assert
write_json full.json
""")
    run(folder, ["yosys", "map.ys"], "map.log")
    top = json.loads((folder / "full.json").read_text())["modules"]["ws4_m2_gen"]
    rename = []
    for name in top["cells"]:
        if (m := re.fullmatch(r"u_core\.(\w+)", name)):
            rename.append(f"rename {name} gen_{m.group(1)}")
    (folder / "names.ys").write_text(
        "read_json full.json\ncd ws4_m2_gen\n" + "\n".join(rename)
        + "\nrename -hide w:*\nrename -enumerate\ncd ..\n"
        + "write_verilog -noattr -noexpr mapped.v\nwrite_json mapped.json\n"
    )
    run(folder, ["yosys", "names.ys"], "names.log")
    n_cells, _ = _check_cells(folder, "ws4_m2_gen")
    print(f"Mapped ws4_m2_gen: {n_cells} cells (S0={len(s0_spine)} stg, S1={len(s1_spine)} stg)", flush=True)
    _route_with_lock(folder, "gen.tcl", "ws4_m2_gen.lef")
    area = sum(float(l.split("\t")[2]) for l in (folder / "cells.tsv").read_text().splitlines()
               if not l.split("\t")[1].removeprefix(mapper.PREFIX).startswith(("tap", "fill", "decap", "diode")))
    print(f"Routed ws4_m2_gen: {area:.2f} um^2 cell area", flush=True)
    return area


def build_dot(folder, lib, design=None):
    folder = Path(folder).resolve()
    if folder.exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    folder.mkdir(parents=True)
    region_v, comb_v = emit_dot_region(design)
    (folder / "dot_region.v").write_text(region_v)
    (folder / "comb_proof.v").write_text(comb_v)
    if design and design.get("tree"):
        run(folder, ["python3", str(Path(__file__).with_name("prove_tree.py")),
                     "comb_proof.v", "--liberty", str(lib), "--scratch", "."], "cec.log")
    else:
        prove_comb(folder, lib)

    (folder / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -sv {"-D WS4_M2_FAST" if design else ""} -D WS4_M2_DOT_MAPPED "{RTL / 'ws4_m2_macro.sv'}" dot_region.v
synth -top ws4_m2_dot -flatten -noabc
splitnets
clean -purge
delete t:$scopeinfo
check -assert
write_json full.json
""")
    run(folder, ["yosys", "map.ys"], "map.log")
    top = json.loads((folder / "full.json").read_text())["modules"]["ws4_m2_dot"]
    rename = []
    for name in top["cells"]:
        if (m := re.fullmatch(r"region\.(\w+)", name)):
            new = f"reg_{m.group(1)}"
        elif (m := re.fullmatch(r"gen_in\[(\d+)\]\.(u_\w+)", name)):
            new = f"{m.group(2)}_{m.group(1)}"
        else:
            new = name
        if new != name:
            rename.append(f"rename {name} {new}")
    (folder / "names.ys").write_text(
        "read_json full.json\ncd ws4_m2_dot\n" + "\n".join(rename)
        + "\nrename -hide w:*\nrename -enumerate\ncd ..\n"
        + "write_verilog -noattr -noexpr mapped.v\nwrite_json mapped.json\n"
    )
    run(folder, ["yosys", "names.ys"], "names.log")
    n_cells, _ = _check_cells(folder, "ws4_m2_dot")
    print(f"Mapped ws4_m2_dot: {n_cells} cells, E0 and E1 pulse banks", flush=True)
    _route_with_lock(folder, "dot.tcl", "ws4_m2_dot.lef", {"M2_FAST": str(int(bool(design)))})
    area = sum(float(l.split("\t")[2]) for l in (folder / "cells.tsv").read_text().splitlines()
               if not l.split("\t")[1].removeprefix(mapper.PREFIX).startswith(("tap", "fill", "decap", "diode")))
    print(f"Routed ws4_m2_dot: {area:.2f} um^2 cell area", flush=True)
    return area


def build_cluster(folder, gen_dir, dot_dir, lib):
    """Route the physical 4-macro shared cluster ([dot0][dot1][gen][dot2][dot3]) in OpenROAD."""
    folder = Path(folder).resolve()
    gen_dir = Path(gen_dir).resolve()
    dot_dir = Path(dot_dir).resolve()
    if folder.exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    folder.mkdir(parents=True)
    (folder / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_liberty -lib -ignore_miss_func "{gen_dir / 'ws4_m2_gen.lib'}"
read_liberty -lib -ignore_miss_func "{dot_dir / 'ws4_m2_dot.lib'}"
read_verilog -sv -D WS4_M2_TOP_MAPPED "{RTL / 'ws4_m2_macro.sv'}"
hierarchy -top ws4_m2_cluster
proc
flatten
cd ws4_m2_cluster
rename gen_col[0].u_dot u_dot_0
rename gen_col[1].u_dot u_dot_1
rename gen_col[2].u_dot u_dot_2
rename gen_col[3].u_dot u_dot_3
cd ..
clean -purge
delete t:$scopeinfo
check -assert
write_verilog -noattr -noexpr mapped.v
write_json mapped.json
""")
    run(folder, ["yosys", "map.ys"], "map.log")
    _route_with_lock(
        folder, "cluster.tcl", None,
        env_extra=dict(GEN_DIR=str(gen_dir.resolve()), DOT_DIR=str(dot_dir.resolve())),
    )
    print(f"Routed 4-macro ws4_m2_cluster in {folder}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--s0", nargs="+", default=list(DEFAULT_S0))
    parser.add_argument("--s1", nargs="+", default=list(DEFAULT_S1))
    args = parser.parse_args()
    out = args.out.resolve()
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    gen_area = build_gen(out / "gen", lib, s0_spine=tuple(args.s0), s1_spine=tuple(args.s1))
    dot_area = build_dot(out / "dot", lib)
    build_cluster(out / "cluster4", out / "gen", out / "dot", lib)
    amort4 = dot_area + gen_area / 4.0
    amort8 = dot_area + gen_area / 8.0
    summary = dict(
        gen_cell_area_um2=round(gen_area, 3),
        dot_cell_area_um2=round(dot_area, 3),
        amortized_4macro_um2=round(amort4, 3),
        amortized_8macro_um2=round(amort8, 3),
        vs_macro_v6_4macro_pct=round(100.0 * (amort4 / 3529.64 - 1.0), 2),
        vs_macro_v6_8macro_pct=round(100.0 * (amort8 / 3529.64 - 1.0), 2),
    )
    (out / "area_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("AREA SUMMARY:", json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
