"""Parallel coupled-RC ngspice stress suite for ws4_m2_cluster (Shmoo, OCV cliff, multi-reset/reload, full 5-macro).

Runs up to `--jobs` concurrent ngspice workers with `OMP_NUM_THREADS=2` (~80 MB RSS per worker ->
< 500 MB RAM total for 5 workers, zero OOM risk).
"""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import numpy as np

from surfing.single_rail import check as sr_check
from surfing.single_rail.corners import scale_spef
from surfing.tile.trace import edges as find_edges, payload_sha256
from ws4_m2.spice_cluster import (
    ACTS, WEIGHTS, _dot4_ws, _emit_sibling_receivers, _extract_block_wires,
    _extract_top_shared_wires, _is_replica_dot_cell, _parse_block, _read_raw_multi,
)
from ws4_pvt.spice_pvt import pwl, stage_split_models


def run_worker_case(root_dir, out_dir, spec, omp_threads=2):
    """Run one single-dot + gen + CTS + 3-sibling coupled-RC ngspice case (parallel-safe, no global lock)."""
    root_dir = Path(root_dir).resolve()
    out_dir = Path(out_dir).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    n_corner = spec.get("n_corner", "tt")
    p_corner = spec.get("p_corner", "tt")
    vdd = spec.get("vdd", 1.80)
    temp_c = spec.get("temp_c", 25)
    rc_scale = spec.get("rc_scale", 1.0)
    ocv_dvth = spec.get("ocv_dvth", 0.0)
    periods_ps = spec["periods_ps"]
    mode = spec.get("mode", "burst")  # "burst" or "reload"

    if mode == "burst":
        n_rst, n_drain = 4, 4
        acts = ACTS
        n_cycles = n_rst + len(acts) + n_drain
        cyc_periods = [float(periods_ps)] * n_cycles
        rst_seq = [1] * n_rst + [0] * (n_cycles - n_rst)
        wload_seq = [1] * n_rst + [0] * (n_cycles - n_rst)
        win_seq = [(WEIGHTS >> (12 - 4 * c)) & 0xF for c in range(4)] + [0] * (n_cycles - 4)
        a_seq = [0] * n_rst + acts + [acts[-1]] * n_drain
        check_launches = [(n_rst + i, _dot4_ws(a, WEIGHTS)) for i, a in enumerate(acts)]
    elif mode == "reload":
        # Two full bursts separated by a 4-cycle reset + weight reload to a completely different matrix W2!
        w1, w2 = 0x1AFF, 0xF953
        acts1 = [0x0000, 0xFFFF, 0x16FF, 0x26FF, 0x7E3B, 0xC81F]
        acts2 = [0xFFFF, 0x0000, 0xA5A5, 0x5A5A, 0x3C91, 0xE724]
        # [4 rst/load W1] + [6 active] + [4 drain] + [4 rst/load W2] + [6 active] + [4 drain] = 28 cycles!
        rst_seq   = [1]*4 + [0]*10 + [1]*4 + [0]*10
        wload_seq = [1]*4 + [0]*10 + [1]*4 + [0]*10
        win_seq   = ([(w1 >> (12 - 4*c)) & 0xF for c in range(4)] + [0]*10 +
                     [(w2 >> (12 - 4*c)) & 0xF for c in range(4)] + [0]*10)
        a_seq     = [0]*4 + acts1 + [acts1[-1]]*4 + [0]*4 + acts2 + [acts2[-1]]*4
        n_cycles = len(rst_seq)
        cyc_periods = [float(periods_ps)] * n_cycles
        check_launches = ([(4 + i, _dot4_ws(a, w1)) for i, a in enumerate(acts1)] +
                          [(18 + i, _dot4_ws(a, w2)) for i, a in enumerate(acts2)])
    else:
        raise ValueError(f"unknown mode {mode}")

    step_ps = max(5, min(25, int(round(min(cyc_periods) / 300.0))))
    t_rise = [300.0]
    for p in cyc_periods:
        t_rise.append(t_rise[-1] + p)
    stop_ps = t_rise[-1] + cyc_periods[-1] * 0.6

    gen_cells, gen_nets, _ = _parse_block(root_dir / "gen", "ws4_m2_gen")
    dot_cells, dot_nets, _ = _parse_block(root_dir / "dot", "ws4_m2_dot")
    def read_s(p):
        t = p.read_text()
        return scale_spef(t, rc_scale) if rc_scale != 1.0 else t

    cts_cells, top_nodes, top_wires, _ = _extract_top_shared_wires(
        read_s(root_dir / "cluster4/routed.spef"), (root_dir / "cluster4/routed.v").read_text(),
    )
    gen_nodes, gen_wires, _ = _extract_block_wires(
        read_s(root_dir / "gen/routed.spef"), gen_nets, "gen",
        {p: top_nodes[f"u_gen:{p}"] for p in ("clk", "rst", "wave0", "wave1", "wtog", "rtog")},
    )
    dot_nodes, dot_wires, _ = _extract_block_wires(
        read_s(root_dir / "dot/routed.spef"), dot_nets, "dot0",
        {p: top_nodes[f"u_dot_0:{p}"] for p in ("clk", "wave0", "wave1", "wtog", "rtog")},
    )
    kinds = {c["type"] for c in gen_cells} | {c["type"] for c in dot_cells} | {c["type"] for c in cts_cells}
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
    cts_insts = [f"Xtop_{c['name']} " + " ".join(cts_pw[p] if p in cts_pw else top_nodes[f"{c['name']}:{p}"] for p in ports[c["type"]]) + f" {subckt_fn(c['type'], False)}" for c in cts_cells]
    gen_insts = emit_cells(gen_cells, gen_nodes, "gen", "vdd_gen", lambda _n: True)
    dot_insts = emit_cells(dot_cells, dot_nodes, "dot0", "vdd_dot", _is_replica_dot_cell)
    sib_insts = []
    for c_idx in (1, 2, 3):
        sib_insts.extend(_emit_sibling_receivers(c_idx, top_nodes, ports, subckt_fn, rail="vdd_sib"))

    clk_edges = []
    for c in range(n_cycles):
        clk_edges.append((t_rise[c], 1)); clk_edges.append((t_rise[c] + 0.5 * cyc_periods[c], 0))
    clk_edges.append((t_rise[n_cycles], 1))
    def seq_pwl(name, node, seq):
        edges = [(t_rise[c] - 0.35 * cyc_periods[c - 1], seq[c]) for c in range(1, n_cycles)]
        return pwl(name, node, seq[0], edges, 30.0, vdd)

    src_lines = [
        pwl("clk", top_nodes["clk"], 0, clk_edges, 80.0, vdd),
        seq_pwl("rst", top_nodes["rst"], rst_seq),
        seq_pwl("w_load", dot_nodes["w_load"], wload_seq),
    ]
    for b in range(4):
        src_lines.append(seq_pwl(f"w_in_{b}", dot_nodes[f"w_in_{b}"], [(v >> b) & 1 for v in win_seq]))
    for b in range(16):
        src_lines.append(seq_pwl(f"a_{b}", dot_nodes[f"a_{b}"], [(v >> b) & 1 for v in a_seq]))

    load_lines = [f"Cdot{b} {dot_nodes[f'dot_q_{b}']} 0 12f" for b in range(10)] + [f"Cwout{b} {dot_nodes[f'w_out_{b}']} 0 12f" for b in range(4)]
    out_dot_nodes = [dot_nodes[f"dot_q_{b}"] for b in range(10)]
    probes = [top_nodes["clk"], dot_nodes["u_clkroot:Y"], dot_nodes["reg_e0_drv0:Y"], dot_nodes["reg_e1_drv:Y"], dot_nodes["reg_g1_drv_0_lo:Y"], dot_nodes["reg_g1_drv_1_lo:Y"]]
    saves = ["i(vdd_dot)", "i(vdd_gen)", "i(vdd_cts)"] + [f"v({n})" for n in dict.fromkeys(out_dot_nodes + probes)]

    (out_dir / "run.sp").write_text("\n".join([
        f"Stress {spec['name']}",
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
    proc = subprocess.run(["ngspice", "-b", "-o", "ngspice.log", "run.sp"], cwd=out_dir, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode or not (out_dir / "trace.raw").exists():
        return dict(name=spec["name"], verdict="error", detail=proc.stdout[-400:])

    time, volts = _read_raw_multi(out_dir / "trace.raw", stop_ps)
    t_arr = np.asarray(time)
    clk_ins_ps = float(np.median([b - a for a, b in zip(find_edges(time, volts[top_nodes["clk"]], 0.5*vdd)["rise_ps"],
                                                        find_edges(time, volts[dot_nodes["u_clkroot:Y"]], 0.5*vdd)["rise_ps"])]))
    errors = []
    min_slk = 1e9
    for launch_c, exp in check_launches:
        t_cap = t_rise[launch_c + 3] + clk_ins_ps
        obs_su = sr_check.output_word(time, volts, t_cap - 100.0, vdd, out_dot_nodes)
        obs_ho = sr_check.output_word(time, volts, t_cap + 80.0, vdd, out_dot_nodes)
        if obs_su != exp:
            errors.append(dict(kind="setup", c=launch_c, exp=exp, obs=obs_su))
        if obs_ho != exp:
            errors.append(dict(kind="hold", c=launch_c, exp=exp, obs=obs_ho))
        win_start = t_rise[launch_c + 2] + clk_ins_ps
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
    # Remove large raw trace after extracting metrics + sha256 so disk doesn't balloon on 30+ Shmoo runs!
    sha = payload_sha256(out_dir / "trace.raw")
    (out_dir / "trace.raw").unlink()
    res = dict(
        name=spec["name"], group=spec["group"], verdict="pass" if not errors else "fail",
        n_corner=n_corner, p_corner=p_corner, vdd=vdd, temp_c=temp_c, rc_scale=rc_scale,
        ocv_dvth_v=ocv_dvth, period_ps=periods_ps, mode=mode,
        n_checked=len(check_launches), n_errors=len(errors),
        min_csa_setup_slack_ps=round(min_slk, 1), e0_peak_v=e0_pk, e1_peak_v=e1_pk,
        errors=errors[:4], samples_sha256=sha,
    )
    (out_dir / "results.json").write_text(json.dumps(res, indent=2) + "\n")
    return res


def run_full_5macro(root_dir, out_dir, *, period_ps=2400.0, omp_threads=4):
    """Simulate ALL 5 macros simultaneously (1x u_gen + 3x CTS + ALL 4x full u_dot_0..3 = 1,697 cells!)."""
    root_dir = Path(root_dir).resolve()
    out_dir = Path(out_dir).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    vdd = 1.80
    weights = [0x1AFF, 0xF953, 0xA7C2, 0x5E8D]
    acts = [0x0000, 0xFFFF, 0x16FF, 0x26FF, 0x16FF, 0x7E3B, 0xC81F, 0xA55A]
    n_rst, n_drain = 4, 4
    n_cycles = n_rst + len(acts) + n_drain
    step_ps = max(6, int(round(period_ps / 260.0)))
    t_rise = [300.0 + period_ps * c for c in range(n_cycles + 1)]
    stop_ps = t_rise[-1] + period_ps * 0.6

    gen_cells, gen_nets, _ = _parse_block(root_dir / "gen", "ws4_m2_gen")
    dot_cells, dot_nets, _ = _parse_block(root_dir / "dot", "ws4_m2_dot")
    cts_cells, top_nodes, top_wires, _ = _extract_top_shared_wires(
        (root_dir / "cluster4/routed.spef").read_text(), (root_dir / "cluster4/routed.v").read_text(),
    )
    gen_nodes, gen_wires, _ = _extract_block_wires(
        (root_dir / "gen/routed.spef").read_text(), gen_nets, "gen",
        {p: top_nodes[f"u_gen:{p}"] for p in ("clk", "rst", "wave0", "wave1", "wtog", "rtog")},
    )
    dot_spef = (root_dir / "dot/routed.spef").read_text()
    dot_blocks = []
    for c in range(4):
        dn, dw, _ = _extract_block_wires(
            dot_spef, dot_nets, f"dot{c}",
            {p: top_nodes[f"u_dot_{c}:{p}"] for p in ("clk", "wave0", "wave1", "wtog", "rtog")},
        )
        dot_blocks.append((dn, dw))

    kinds = {c["type"] for c in gen_cells} | {c["type"] for c in dot_cells} | {c["type"] for c in cts_cells}
    ports = stage_split_models(out_dir, "tt", "tt", kinds, ocv_dvth=0.0)
    def emit_cells(cell_list, node_map, prefix, rail):
        pw = dict(VGND="0", VNB="0", VPB=rail, VPWR=rail)
        return [f"X{prefix}_{c['name']} " + " ".join(pw[p] if p in pw else node_map[f"{c['name']}:{p}"] for p in ports[c["type"]]) + f" {c['type']}" for c in cell_list]

    cts_pw = dict(VGND="0", VNB="0", VPB="vdd_all", VPWR="vdd_all")
    insts = [f"Xtop_{c['name']} " + " ".join(cts_pw[p] if p in cts_pw else top_nodes[f"{c['name']}:{p}"] for p in ports[c["type"]]) + f" {c['type']}" for c in cts_cells]
    insts += emit_cells(gen_cells, gen_nodes, "gen", "vdd_all")
    wires = list(top_wires) + list(gen_wires)
    for c in range(4):
        insts += emit_cells(dot_cells, dot_blocks[c][0], f"dot{c}", "vdd_all")
        wires += dot_blocks[c][1]

    clk_edges = []
    for c in range(n_cycles):
        clk_edges.append((t_rise[c], 1)); clk_edges.append((t_rise[c] + 0.5 * period_ps, 0))
    clk_edges.append((t_rise[n_cycles], 1))
    src_lines = [
        pwl("clk", top_nodes["clk"], 0, clk_edges, 80.0, vdd),
        pwl("rst", top_nodes["rst"], 1, [(t_rise[n_rst] - 0.35 * period_ps, 0)], 30.0, vdd),
    ]
    a_seq = [0]*n_rst + acts + [acts[-1]]*n_drain
    for c in range(4):
        dn = dot_blocks[c][0]
        src_lines.append(pwl(f"wl_{c}", dn["w_load"], 1, [(t_rise[n_rst] - 0.35 * period_ps, 0)], 30.0, vdd))
        wseq = [(weights[c] >> (12 - 4*k)) & 0xF for k in range(4)] + [0]*(n_cycles - 4)
        for b in range(4):
            src_lines.append(pwl(f"win_{c}_{b}", dn[f"w_in_{b}"], (wseq[0] >> b) & 1,
                                 [(t_rise[k] - 0.35*period_ps, (wseq[k] >> b) & 1) for k in range(1, n_cycles)], 30.0, vdd))
        for b in range(16):
            src_lines.append(pwl(f"a_{c}_{b}", dn[f"a_{b}"], (a_seq[0] >> b) & 1,
                                 [(t_rise[k] - 0.35*period_ps, (a_seq[k] >> b) & 1) for k in range(1, n_cycles)], 30.0, vdd))

    loads = []
    saves = ["i(vdd_all)", f"v({top_nodes['clk']})"]
    for c in range(4):
        dn = dot_blocks[c][0]
        saves.append(f"v({dn['u_clkroot:Y']})")
        for b in range(10):
            loads.append(f"Cd_{c}_{b} {dn[f'dot_q_{b}']} 0 12f")
            saves.append(f"v({dn[f'dot_q_{b}']})")
        for b in range(4):
            loads.append(f"Cw_{c}_{b} {dn[f'w_out_{b}']} 0 12f")

    (out_dir / "run.sp").write_text("\n".join([
        f"Full 5-macro ws4_m2_cluster (1697 cells) T={period_ps}ps",
        ".option scale=1u klu method=gear",
        ".temp 25",
        '.include "models.spice"',
        '.include "hd.spice"',
        f"Vdd_all vdd_all 0 {vdd}",
        *src_lines, *insts, *wires, *loads,
        ".save " + " ".join(dict.fromkeys(saves)),
        ".control", f"tran {step_ps}p {stop_ps:.15g}p 0 {step_ps}p", "write trace.raw", "quit", ".endc", ".end", "",
    ]))
    env = {**os.environ, "OMP_NUM_THREADS": str(omp_threads)}
    proc = subprocess.run(["ngspice", "-b", "-o", "ngspice.log", "run.sp"], cwd=out_dir, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode or not (out_dir / "trace.raw").exists():
        raise RuntimeError(f"full 5-macro ngspice failed in {out_dir}")

    time, volts = _read_raw_multi(out_dir / "trace.raw", stop_ps)
    clk_in = find_edges(time, volts[top_nodes["clk"]], 0.9)["rise_ps"]
    errors = []
    per_macro = {}
    for c in range(4):
        dn = dot_blocks[c][0]
        ins = float(np.median([b - a for a, b in zip(clk_in, find_edges(time, volts[dn["u_clkroot:Y"]], 0.9)["rise_ps"])]))
        nodes = [dn[f"dot_q_{b}"] for b in range(10)]
        exps = [_dot4_ws(a, weights[c]) for a in acts]
        ok_cnt = 0
        for i, exp in enumerate(exps):
            t_cap = t_rise[n_rst + i + 3] + ins
            su = sr_check.output_word(time, volts, t_cap - 100.0, vdd, nodes)
            ho = sr_check.output_word(time, volts, t_cap + 80.0, vdd, nodes)
            if su == exp and ho == exp:
                ok_cnt += 1
            else:
                errors.append(dict(macro=c, launch=i, exp=exp, su=su, ho=ho))
        per_macro[f"u_dot_{c}"] = dict(weight=hex(weights[c]), clk_ins_ps=round(ins, 1), passed=f"{ok_cnt}/{len(exps)}")

    occ = t_rise[n_rst + 3 : n_rst + len(acts) + 1]
    tot_pj = float(np.mean(sr_check.energy(time, volts["i(vdd_all)"], vdd, occ)["root_intervals_pj"]))
    sha = payload_sha256(out_dir / "trace.raw")
    (out_dir / "trace.raw").unlink()
    res = dict(
        verdict="pass" if not errors else "fail",
        period_ps=period_ps,
        total_cells=len(insts),
        per_macro=per_macro,
        cluster_total_pj_per_cycle=round(tot_pj, 4),
        per_dot_pj=round(tot_pj / 4.0, 4),
        per_mac_pj=round(tot_pj / 16.0, 4),
        errors=errors[:8],
        samples_sha256=sha,
    )
    (out_dir / "results.json").write_text(json.dumps(res, indent=2) + "\n")
    print(f"[5-MACRO {'PASS' if not errors else 'FAIL'}] T={period_ps}ps ({len(insts)} cells) | "
          f"{tot_pj/4:.3f} pJ/dot ({tot_pj/16:.3f} pJ/MAC) | {per_macro}", flush=True)
    return res


def build_stress_specs():
    specs = []
    # 1. Empirical Shmoo sweeps across TT, FF (1.95V -40C RC0.8), SS (1.40V -40C RC1.2)
    for t in (1600, 1700, 1800, 1900, 2000, 2400, 3000, 3600, 4200, 4600, 4800, 5000, 5200, 5400):
        specs.append(dict(name=f"shmoo_tt_{t}", group="shmoo_tt", n_corner="tt", p_corner="tt",
                          vdd=1.80, temp_c=25, rc_scale=1.0, ocv_dvth=0.0, periods_ps=float(t)))
    for t in (1000, 1100, 1200, 1300, 1500, 2000, 2500, 2800, 3000, 3200):
        specs.append(dict(name=f"shmoo_ff_{t}", group="shmoo_ff", n_corner="ff", p_corner="ff",
                          vdd=1.95, temp_c=-40, rc_scale=0.8, ocv_dvth=0.0, periods_ps=float(t)))
    for t in (8000, 9000, 10000, 12000, 15000, 18000, 20000, 22000):
        specs.append(dict(name=f"shmoo_ss_{t}", group="shmoo_ss", n_corner="ss", p_corner="ss",
                          vdd=1.40, temp_c=-40, rc_scale=1.2, ocv_dvth=0.0, periods_ps=float(t)))
    # 2. Differential Vth OCV cliff sweep at TT 2400 ps
    for mv in (+35, -35, +50, -50, +65, -65):
        specs.append(dict(name=f"ocv_{mv:+d}mV", group="ocv_cliff", n_corner="tt", p_corner="tt",
                          vdd=1.80, temp_c=25, rc_scale=1.0, ocv_dvth=mv / 1000.0, periods_ps=2400.0))
    # 3. 28-cycle multi-reset + mid-run weight reload bursts at TT, FF, SS
    specs.append(dict(name="reload_tt_2000", group="reload", mode="reload", n_corner="tt", p_corner="tt",
                      vdd=1.80, temp_c=25, rc_scale=1.0, ocv_dvth=0.0, periods_ps=2000.0))
    specs.append(dict(name="reload_ff_1500", group="reload", mode="reload", n_corner="ff", p_corner="ff",
                      vdd=1.95, temp_c=-40, rc_scale=0.8, ocv_dvth=0.0, periods_ps=1500.0))
    specs.append(dict(name="reload_ss_12000", group="reload", mode="reload", n_corner="ss", p_corner="ss",
                      vdd=1.40, temp_c=-40, rc_scale=1.2, ocv_dvth=0.0, periods_ps=12000.0))
    return specs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--omp", type=int, default=2)
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    specs = build_stress_specs()
    results = {}
    with ProcessPoolExecutor(max_workers=args.jobs) as ex:
        futs = {ex.submit(run_worker_case, root, out / s["name"], s, args.omp): s["name"] for s in specs}
        for fut in as_completed(futs):
            res = fut.result()
            results[res["name"]] = res
            print(f"[{res['verdict'].upper():4s}] {res['name']:18s} | T={res.get('period_ps')}ps | "
                  f"ocv={res.get('ocv_dvth_v', 0):+.3f}V | CSA_slk={res.get('min_csa_setup_slack_ps')}ps | "
                  f"err={res.get('n_errors')}", flush=True)
            (out / "stress.json").write_text(json.dumps(results, indent=2) + "\n")

    # Run full all-5-macro (1,697-cell) simultaneous simulation at TT 2400 ps and TT 2000 ps!
    full5 = {}
    for per in (2400.0, 2000.0):
        full5[f"tt_{int(per)}"] = run_full_5macro(root, out / f"full5_tt_{int(per)}", period_ps=per, omp_threads=4)
    results["full_5macro"] = full5
    (out / "stress.json").write_text(json.dumps(results, indent=2) + "\n")
    print("=== STRESS SUITE COMPLETE ===", flush=True)


if __name__ == "__main__":
    main()
