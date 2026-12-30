"""Build, route, multi-corner STA, and coupled-RC ngspice verification of 8-macro ws4_m2_cluster8."""

import argparse
from collections import defaultdict
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

from surfing.single_rail import check as sr_check
from surfing.single_rail.corners import scale_spef
from surfing.tile.trace import edges as find_edges, payload_sha256
from ws4.build import LIB, ROOT, RTL, run
from ws4_m2.build import _route_with_lock
from ws4_m2.spice_cluster import (
    ACTS, WEIGHTS, _dot4_ws, _emit_sibling_receivers, _extract_block_wires,
    _is_replica_dot_cell, _parse_block, _prefix_wires, _read_raw_multi,
)
from ws4_m2.sta_cluster import STA_TCL, evaluate_corner
from ws4_pvt.spice_pvt import pwl, stage_split_models
from ws4_pvt.sta_pvt import LIB_DIR, measure_latch_limits

STA8_TCL = STA_TCL.replace("link_design ws4_m2_cluster", "link_design ws4_m2_cluster8").replace(
    "foreach c {0 1 2 3}", "foreach c {0 1 2 3 4 5 6 7}"
)


def build_cluster8(folder, gen_dir, dot_dir, lib):
    folder = Path(folder).resolve()
    gen_dir = Path(gen_dir).resolve()
    dot_dir = Path(dot_dir).resolve()
    if folder.exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    folder.mkdir(parents=True)
    renames = "\n".join(f"rename gen_col[{c}].u_dot u_dot_{c}" for c in range(8))
    (folder / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_liberty -lib -ignore_miss_func "{gen_dir / 'ws4_m2_gen.lib'}"
read_liberty -lib -ignore_miss_func "{dot_dir / 'ws4_m2_dot.lib'}"
read_verilog -sv -D WS4_M2_TOP_MAPPED "{RTL / 'ws4_m2_array.sv'}"
hierarchy -top ws4_m2_cluster8
proc
flatten
cd ws4_m2_cluster8
{renames}
cd ..
clean -purge
delete t:$scopeinfo
check -assert
write_verilog -noattr -noexpr mapped.v
write_json mapped.json
""")
    run(folder, ["yosys", "map.ys"], "map.log")
    _route_with_lock(
        folder, "cluster8.tcl", None,
        env_extra=dict(GEN_DIR=str(gen_dir), DOT_DIR=str(dot_dir)),
    )
    print(f"Routed 8-macro ws4_m2_cluster8 in {folder}", flush=True)


def evaluate_corner8(root_dir, lib, spefs, ocv=0.05, unc_ps=20.0):
    with TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        (tdir / "run.tcl").write_text(STA8_TCL)
        p = subprocess.run(
            ["sta", "-no_init", "-exit", "run.tcl"], cwd=tdir, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={
                **os.environ,
                "LIB": str(lib),
                "GEN_V": str(root_dir / "gen/routed.v"),
                "DOT_V": str(root_dir / "dot/routed.v"),
                "TOP_V": str(root_dir / "cluster8/routed.v"),
                "GEN_SPEF": str(spefs["gen"]),
                "DOT_SPEF": str(spefs["dot"]),
                "TOP_SPEF": str(spefs["top"]),
            },
        )
        if p.returncode:
            raise RuntimeError(f"STA8 failed on {lib.name}:\n{p.stdout[-1500:]}")
        vals = {}
        for line in p.stdout.splitlines():
            parts = line.split()
            if parts and parts[0] in ("CLK", "WAVE", "S0", "E0", "S1", "E1", "OUT", "SLEW", "WTOG"):
                vals[parts[0]] = [float(x) for x in parts[1:]]

    lck_min, lck_max, gck_min, gck_max, wave1_fork = vals["CLK"]
    w0_min, w0_max, w1_min, w1_max, w0_im_skew, w1_im_skew = vals["WAVE"]
    s0_min, s0_max = vals["S0"]
    e0o_min, e0o_max, e0c_min, e0c_max = vals["E0"]
    s1_min, s1_max = vals["S1"]
    e1o_min, e1o_max, e1c_min, e1c_max = vals["E1"]
    out_max, wq_max = vals["OUT"]
    g_slew, = vals["SLEW"]
    e1b_fall_max, wtog_min, wtog_max = vals["WTOG"]

    lt_su, lt_ho, lt_min_pw = measure_latch_limits(lib, g_slew / 1000.0)
    s0_min_r, s0_max_r = s0_min - lck_min, s0_max - lck_min
    e0o_min_r, e0c_min_r, e0c_max_r = e0o_min - lck_max, e0c_min - lck_max, e0c_max - lck_min
    s1_min_r, s1_max_r = s1_min - lck_min, s1_max - lck_min
    e1o_min_r, e1c_min_r, e1c_max_r = e1o_min - lck_max, e1c_min - lck_max, e1c_max - lck_min
    out_max_r, wq_max_r = out_max - lck_min, wq_max - lck_min

    wtog_m = (wtog_min - wave1_fork) * (1 - ocv) - (e1b_fall_max - wave1_fork) * (1 + ocv)
    w_e0 = (e0c_min - e0o_max) + (w0_max - w0_min) - w0_im_skew
    w_e1 = (e1c_min - e1o_max) + (w1_max - w1_min) - w1_im_skew
    pw0_m = w_e0 * (1 - ocv) - lt_min_pw
    pw1_m = w_e1 * (1 - ocv) - lt_min_pw
    s0_su_m = e0c_min_r * (1 - ocv) - (s0_max_r * (1 + ocv) + lt_su + unc_ps)
    s1_su_m = e1c_min_r * (1 - ocv) - (s1_max_r * (1 + ocv) + lt_su + unc_ps)

    csa_budget = 0.40 * s0_max_r
    t_b0_ho = e0c_max_r * (1 + ocv) - s0_min_r * (1 - ocv) + lt_ho + unc_ps
    t_b1_ho = e1c_max_r * (1 + ocv) - s1_min_r * (1 - ocv) + lt_ho + unc_ps
    t_cap3_su = (max(out_max_r, e1c_max_r + max(0.0, out_max_r - s1_max_r)) * (1 + ocv) + csa_budget + unc_ps) / 3.0
    t_spine = 2.0 * max(w_e0, w_e1) * (1 + ocv) + 2.0 * unc_ps
    t_wtog_next = (wtog_max - wave1_fork) * (1 + ocv) - (e1o_min - wave1_fork) * (1 - ocv) + unc_ps
    t_lo = max(t_b0_ho, t_b1_ho, t_cap3_su, t_spine, t_wtog_next, wq_max_r * (1 + ocv) + unc_ps)
    t_hi = e1o_min_r * (1 - ocv) - (unc_ps + 50.0)
    band_ratio = t_hi / t_lo if t_lo > 0 else 0.0
    pipe2_t = s0_max_r * (1 + ocv) + lt_su + unc_ps
    passed = all(m > 0 for m in (s0_su_m, s1_su_m, pw0_m, pw1_m, wtog_m)) and (t_hi > t_lo * 1.15)
    return dict(
        corner=lib.stem.removeprefix("sky130_fd_sc_hd__"),
        passed=passed,
        clk_skew_ps=round(lck_max - lck_min, 2),
        wave0_skew_ps=round(w0_im_skew, 2),
        wave1_skew_ps=round(w1_im_skew, 2),
        s0_max_ps=round(s0_max_r, 1),
        s0_su_m_ps=round(s0_su_m, 1),
        s1_max_ps=round(s1_max_r, 1),
        s1_su_m_ps=round(s1_su_m, 1),
        pw_m_ps=round(min(pw0_m, pw1_m), 1),
        wtog_m_ps=round(wtog_m, 1),
        t_lo_ps=round(t_lo, 1),
        t_hi_ps=round(t_hi, 1),
        band_ratio=round(band_ratio, 3),
        t_lo_vs_pipe2=round(t_lo / pipe2_t, 3),
    )


def run_sta8(root_dir, ocv=0.05, rcs=(0.8, 1.0, 1.2), out_json=None):
    root = Path(root_dir).resolve()
    libs = sorted(LIB_DIR.glob("sky130_fd_sc_hd__*.lib"))
    raw_spefs = {k: (root / p / "routed.spef").read_text()
                 for k, p in (("gen", "gen"), ("dot", "dot"), ("top", "cluster8"))}
    all_rows = []
    with TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        for rc in rcs:
            if rc == 1.0:
                spefs = {k: root / p / "routed.spef" for k, p in (("gen", "gen"), ("dot", "dot"), ("top", "cluster8"))}
            else:
                spefs = {}
                for k, txt in raw_spefs.items():
                    sp = tdir / f"{k}_rc{rc:g}.spef"
                    sp.write_text(scale_spef(txt, rc))
                    spefs[k] = sp
            print(f"\n=== 8-Macro Shared Cluster ({root.name}) | RC={rc:g}x | OCV=+-{ocv*100:.0f}% ===")
            print(f"{'Corner':17s} | {'Pass':4s} | {'wSkw':5s} | {'S0_max':6s} {'S0su':6s} | {'S1_max':6s} {'S1su':6s} | {'pw_m':5s} {'wt_m':5s} | {'[T_lo .. T_hi]':17s} {'Band':5s} {'/p2':5s}")
            print("-" * 122)
            for lib in libs:
                row = evaluate_corner8(root, lib, spefs, ocv=ocv)
                row["rc"] = rc
                all_rows.append(row)
                print(
                    f"{row['corner']:17s} | {'PASS' if row['passed'] else 'FAIL':4s} | "
                    f"{max(row['wave0_skew_ps'], row['wave1_skew_ps']):5.1f} | "
                    f"{row['s0_max_ps']:6.0f} {row['s0_su_m_ps']:6.0f} | "
                    f"{row['s1_max_ps']:6.0f} {row['s1_su_m_ps']:6.0f} | "
                    f"{row['pw_m_ps']:5.0f} {row['wtog_m_ps']:5.0f} | "
                    f"[{row['t_lo_ps']:6.0f} .. {row['t_hi_ps']:6.0f}] {row['band_ratio']:4.2f}x {row['t_lo_vs_pipe2']:5.3f}"
                )
    n_pass = sum(r["passed"] for r in all_rows)
    print(f"\nCluster8 Summary: {n_pass}/{len(all_rows)} corner-RC cases PASSED (OCV=+-{ocv*100:.0f}%).", flush=True)
    if out_json:
        Path(out_json).write_text(json.dumps(all_rows, indent=2) + "\n")
    return n_pass, len(all_rows), all_rows


def run_spice8_case(root_dir, out_dir, *, n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,
                    periods_ps=2400.0, rc_scale=1.0, ocv_dvth=0.0, omp_threads=2, use_lock=False):
    """Coupled-RC ngspice on physical 8-macro cluster8 (u_gen + CTS + top RC + u_dot_0 + 7 siblings)."""
    from surfing.extracted import network

    root_dir = Path(root_dir).resolve()
    out_dir = Path(out_dir).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    n_rst, n_drain = 4, 4
    n_cycles = n_rst + len(ACTS) + n_drain
    cyc_periods = [float(periods_ps)] * n_cycles if isinstance(periods_ps, (int, float)) else [float(periods_ps[i % len(periods_ps)]) for i in range(n_cycles)]
    step_ps = max(4, min(25, int(round(min(cyc_periods) / 320.0))))
    t_rise = [300.0]
    for p in cyc_periods:
        t_rise.append(t_rise[-1] + p)
    stop_ps = t_rise[-1] + cyc_periods[-1] * 0.6
    expected_dots = [_dot4_ws(a16, WEIGHTS) for a16 in ACTS]

    gen_cells, gen_nets, _ = _parse_block(root_dir / "gen", "ws4_m2_gen")
    dot_cells, dot_nets, _ = _parse_block(root_dir / "dot", "ws4_m2_dot")

    def read_spef_scaled(path):
        txt = path.read_text()
        return scale_spef(txt, rc_scale) if rc_scale != 1.0 else txt

    top_spef = read_spef_scaled(root_dir / "cluster8/routed.spef")
    gen_spef = read_spef_scaled(root_dir / "gen/routed.spef")
    dot_spef = read_spef_scaled(root_dir / "dot/routed.spef")
    top_v = (root_dir / "cluster8/routed.v").read_text()

    cts_cells = []
    for m in re.finditer(r"sky130_fd_sc_hd__(\w+)\s+(\w+)\s*\(\.A\((\w+)\),\s*\.X\((\w+)\)\);", top_v):
        cts_cells.append(dict(type=m.group(1), name=m.group(2), A=m.group(3), X=m.group(4)))
    macro_clk = dict(re.findall(r"ws4_m2_(?:dot|gen)\s+(u_\w+)\s*\(\.clk\((\w+)\)", top_v))

    shared_nets = {
        "clk": {"clk": "output"},
        "rst": {"rst": "output", "u_gen:rst": "input"},
        "wave0": {"u_gen:wave0": "output", **{f"u_dot_{c}:wave0": "input" for c in range(8)}},
        "wave1": {"u_gen:wave1": "output", **{f"u_dot_{c}:wave1": "input" for c in range(8)}},
        "wtog": {"u_gen:wtog": "output", **{f"u_dot_{c}:wtog": "input" for c in range(8)}},
        "rtog": {"u_gen:rtog": "output", **{f"u_dot_{c}:rtog": "input" for c in range(8)}},
    }
    for c in cts_cells:
        shared_nets.setdefault(c["A"], {})[f"{c['name']}:A"] = "input"
        shared_nets.setdefault(c["X"], {})[f"{c['name']}:X"] = "output"
    for inst, net in macro_clk.items():
        shared_nets.setdefault(net, {})[f"{inst}:clk"] = "input"

    head, *sections = top_spef.split("\n*D_NET ")
    name_map = dict(re.findall(r"^(\*\d+)\s+(\S+)$", head, re.M))
    def _resolve(tok):
        pre, sep, suf = tok.partition(":")
        return name_map.get(pre, pre) + sep + suf
    pin_to_net = {pin: n for n, pins in shared_nets.items() for pin in pins}
    def _owner(pin):
        if pin in pin_to_net:
            return pin_to_net[pin]
        pre = pin.split(":")[0]
        return pre if pre in shared_nets else None

    kept = []
    for section in sections:
        lines = section.splitlines()
        net = _resolve(lines[0].split()[0])
        if net not in shared_nets:
            continue
        out_l = [lines[0]]
        in_cap = False
        for row in lines[1:]:
            f = row.split()
            if not f:
                out_l.append(row); continue
            if f[0].startswith("*") and f[0] not in ("*I", "*P"):
                in_cap = (f[0] == "*CAP"); out_l.append(row); continue
            if in_cap and len(f) == 4:
                n1, n2 = _owner(_resolve(f[1])), _owner(_resolve(f[2]))
                if n1 is not None and n2 is not None:
                    out_l.append(row)
                elif n1 == net:
                    out_l.append(f"{f[0]} {f[1]} {f[3]}")
                elif n2 == net:
                    out_l.append(f"{f[0]} {f[2]} {f[3]}")
                continue
            out_l.append(row)
        kept.append("\n".join(out_l))
    filtered_spef = head + "\n*D_NET " + "\n*D_NET ".join(kept)
    top_nodes = {pin: "top_" + pin.replace(":", "_").lower() for pins in shared_nets.values() for pin in pins}
    raw_top, top_stats = network.wires(dict(nets=shared_nets), filtered_spef, top_nodes, coupled=True)
    top_wires = _prefix_wires(raw_top, "top", top_nodes.values())

    gen_nodes, gen_wires, _ = _extract_block_wires(
        gen_spef, gen_nets, "gen",
        {p: top_nodes[f"u_gen:{p}"] for p in ("clk", "rst", "wave0", "wave1", "wtog", "rtog")},
    )
    dot_nodes, dot_wires, _ = _extract_block_wires(
        dot_spef, dot_nets, "dot0",
        {p: top_nodes[f"u_dot_0:{p}"] for p in ("clk", "wave0", "wave1", "wtog", "rtog")},
    )

    kinds = ({c["type"] for c in gen_cells} | {c["type"] for c in dot_cells} | {c["type"] for c in cts_cells})
    ports = stage_split_models(out_dir, n_corner, p_corner, kinds, ocv_dvth=ocv_dvth)
    def subckt_fn(kind, is_rep):
        return kind if ocv_dvth == 0.0 else kind + ("_rep" if is_rep else "_dp")

    def emit_cells(cell_list, node_map, prefix, rail, rep_fn):
        pw = dict(VGND="0", VNB="0", VPB=rail, VPWR=rail)
        return [
            f"X{prefix}_{c['name']} " + " ".join(pw[p] if p in pw else node_map[f"{c['name']}:{p}"] for p in ports[c["type"]]) + f" {subckt_fn(c['type'], rep_fn(c['name']))}"
            for c in cell_list
        ]

    cts_pw = dict(VGND="0", VNB="0", VPB="vdd_cts", VPWR="vdd_cts")
    cts_insts = [
        f"Xtop_{c['name']} " + " ".join(cts_pw[p] if p in cts_pw else top_nodes[f"{c['name']}:{p}"] for p in ports[c["type"]]) + f" {subckt_fn(c['type'], False)}"
        for c in cts_cells
    ]
    gen_insts = emit_cells(gen_cells, gen_nodes, "gen", "vdd_gen", lambda _n: True)
    dot_insts = emit_cells(dot_cells, dot_nodes, "dot0", "vdd_dot", _is_replica_dot_cell)
    sib_insts = []
    for c_idx in range(1, 8):
        sib_insts.extend(_emit_sibling_receivers(c_idx, top_nodes, ports, subckt_fn, rail="vdd_sib"))

    clk_edges = []
    for c in range(n_cycles):
        clk_edges.append((t_rise[c], 1)); clk_edges.append((t_rise[c] + 0.5 * cyc_periods[c], 0))
    clk_edges.append((t_rise[n_cycles], 1))
    win_seq = [(WEIGHTS >> (12 - 4 * c)) & 0xF for c in range(4)] + [0] * (n_cycles - 4)
    a_seq = [0] * n_rst + ACTS + [ACTS[-1]] * n_drain
    src_lines = [
        pwl("clk", top_nodes["clk"], 0, clk_edges, 80.0, vdd),
        pwl("rst", top_nodes["rst"], 1, [(t_rise[n_rst] - 0.35 * cyc_periods[n_rst - 1], 0)], 30.0, vdd),
        pwl("w_load", dot_nodes["w_load"], 1, [(t_rise[n_rst] - 0.35 * cyc_periods[n_rst - 1], 0)], 30.0, vdd),
    ]
    for b in range(4):
        edges = [(t_rise[c] - 0.35 * cyc_periods[c - 1], (win_seq[c] >> b) & 1) for c in range(1, n_cycles)]
        src_lines.append(pwl(f"w_in_{b}", dot_nodes[f"w_in_{b}"], (win_seq[0] >> b) & 1, edges, 30.0, vdd))
    for b in range(16):
        edges = [(t_rise[c] - 0.35 * cyc_periods[c - 1], (a_seq[c] >> b) & 1) for c in range(1, n_cycles)]
        src_lines.append(pwl(f"a_{b}", dot_nodes[f"a_{b}"], (a_seq[0] >> b) & 1, edges, 30.0, vdd))

    load_lines = [f"Cdot{b} {dot_nodes[f'dot_q_{b}']} 0 12f" for b in range(10)] + [f"Cwout{b} {dot_nodes[f'w_out_{b}']} 0 12f" for b in range(4)]
    out_dot_nodes = [dot_nodes[f"dot_q_{b}"] for b in range(10)]
    out_wout_nodes = [dot_nodes[f"w_out_{b}"] for b in range(4)]
    probes = [top_nodes["clk"], dot_nodes["u_clkroot:Y"], dot_nodes["reg_e0_drv0:Y"], dot_nodes["reg_e1_drv:Y"], dot_nodes["reg_g1_drv_0_lo:Y"], dot_nodes["reg_g1_drv_1_lo:Y"]]
    saves = ["i(vdd_dot)", "i(vdd_gen)", "i(vdd_cts)"] + [f"v({n})" for n in dict.fromkeys(out_dot_nodes + out_wout_nodes + probes)]

    (out_dir / "run.sp").write_text("\n".join([
        f"Routed ws4_m2_cluster8 ({n_corner}/{p_corner}, {vdd}V, {temp_c}C, rc={rc_scale}, ocv={ocv_dvth:+.3f}V)",
        ".option scale=1u klu method=gear",
        f".temp {temp_c}",
        '.include "models.spice"',
        '.include "hd.spice"',
        f"Vdd_dot vdd_dot 0 {vdd}", f"Vdd_gen vdd_gen 0 {vdd}", f"Vdd_cts vdd_cts 0 {vdd}", f"Vdd_sib vdd_sib 0 {vdd}",
        *src_lines, *cts_insts, *gen_insts, *dot_insts, *sib_insts, *top_wires, *gen_wires, *dot_wires, *load_lines,
        ".save " + " ".join(saves),
        ".control", f"tran {step_ps}p {stop_ps:.15g}p 0 {step_ps}p", "write trace.raw", "quit", ".endc", ".end", "",
    ]))

    env = {**os.environ, "OMP_NUM_THREADS": str(omp_threads)}
    def _exec():
        proc = subprocess.run(["ngspice", "-b", "-o", "ngspice.log", "run.sp"], cwd=out_dir, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if proc.returncode or not (out_dir / "trace.raw").exists():
            raise RuntimeError(f"ngspice failed in {out_dir}")
    if use_lock:
        with (ROOT / "build/surfing/spice.lock").open("a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            _exec()
    else:
        _exec()

    time, volts = _read_raw_multi(out_dir / "trace.raw", stop_ps)
    t_arr = np.asarray(time)
    clk_ins_ps = float(np.median([b - a for a, b in zip(find_edges(time, volts[top_nodes["clk"]], 0.5*vdd)["rise_ps"],
                                                        find_edges(time, volts[dot_nodes["u_clkroot:Y"]], 0.5*vdd)["rise_ps"])]))
    errors = []
    min_slk = 1e9
    for i, exp in enumerate(expected_dots):
        t_cap = t_rise[n_rst + i + 3] + clk_ins_ps
        obs_su = sr_check.output_word(time, volts, t_cap - 100.0, vdd, out_dot_nodes)
        obs_ho = sr_check.output_word(time, volts, t_cap + 80.0, vdd, out_dot_nodes)
        if obs_su != exp:
            errors.append(dict(kind="setup", launch=i, expected=exp, observed=obs_su))
        if obs_ho != exp:
            errors.append(dict(kind="hold", launch=i, expected=exp, observed=obs_ho))
        win_start = t_rise[n_rst + i + 2] + clk_ins_ps
        mask = (t_arr >= win_start) & (t_arr <= t_cap)
        ts = t_arr[mask]
        valid = np.ones(len(ts), dtype=bool)
        for bit, node in enumerate(out_dot_nodes):
            v = np.asarray(volts[node])[mask]
            valid &= (v >= 0.90 * vdd) if ((exp >> bit) & 1) else (v <= 0.10 * vdd)
        bad = np.where(~valid)[0]
        slk = t_cap - (float(ts[bad[-1]]) if len(bad) else win_start)
        if slk < min_slk:
            min_slk = slk

    e0_pk = round(float(max(volts[dot_nodes["reg_e0_drv0:Y"]])), 4)
    e1_pk = round(float(max(volts[dot_nodes["reg_e1_drv:Y"]])), 4)
    g0_pk = round(float(max(volts[dot_nodes["reg_g1_drv_0_lo:Y"]])), 4)
    g1_pk = round(float(max(volts[dot_nodes["reg_g1_drv_1_lo:Y"]])), 4)
    if min(e0_pk, e1_pk, g0_pk, g1_pk) < 0.90 * vdd:
        errors.append(dict(kind="weak_pulse", peaks=[e0_pk, e1_pk, g0_pk, g1_pk]))
    occ = t_rise[n_rst + 3 : n_rst + len(ACTS) + 1]
    dot_pj = float(np.mean(sr_check.energy(time, volts["i(vdd_dot)"], vdd, occ)["root_intervals_pj"]))
    gen_pj = float(np.mean(sr_check.energy(time, volts["i(vdd_gen)"], vdd, occ)["root_intervals_pj"]))
    cts_pj = float(np.mean(sr_check.energy(time, volts["i(vdd_cts)"], vdd, occ)["root_intervals_pj"]))
    amort8 = dot_pj + (gen_pj + cts_pj) / 8.0
    res = dict(
        verdict="pass" if not errors else "fail",
        n_corner=n_corner, p_corner=p_corner, vdd=vdd, temp_c=temp_c, rc_scale=rc_scale, ocv_dvth_v=ocv_dvth,
        period_ps=periods_ps, clk_ins_ps=round(clk_ins_ps, 1), min_csa_setup_slack_ps=round(min_slk, 1),
        e0_peak_v=e0_pk, e1_peak_v=e1_pk, g1_peaks_v=[g0_pk, g1_pk],
        dot_pj=round(dot_pj, 4), gen_pj=round(gen_pj, 4), cts_pj=round(cts_pj, 4),
        amort8_pj_per_dot=round(amort8, 4), amort8_pj_per_mac=round(amort8 / 4.0, 4),
        top_wire_stats=top_stats, errors=errors, samples_sha256=payload_sha256(out_dir / "trace.raw"),
    )
    (out_dir / "results.json").write_text(json.dumps(res, indent=2) + "\n")
    print(f"[CL8 {'PASS' if not errors else 'FAIL':4s}] {n_corner}/{p_corner} {vdd:.2f}V {temp_c:4d}C rc={rc_scale:g} T={periods_ps}ps | "
          f"CSA_slk={min_slk:6.0f}ps | E0/E1={e0_pk:.2f}/{e1_pk:.2f}V | {amort8:.3f} pJ/dot ({amort8/4:.3f} pJ/MAC)", flush=True)
    return res


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    if not (root / "cluster8").exists():
        build_cluster8(root / "cluster8", root / "gen", root / "dot", lib)
    run_sta8(root, ocv=0.05, rcs=(0.8, 1.0, 1.2), out_json=root / "sta8_ocv5.json")
    run_sta8(root, ocv=0.00, rcs=(1.0,), out_json=root / "sta8_nom.json")


if __name__ == "__main__":
    main()
