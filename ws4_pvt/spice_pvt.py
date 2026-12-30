"""Full-macro coupled-RC ngspice transistor-level verification of ws4_pvt_macro.

Simulates ALL ~510 cells + full coupled-RC SPEF interconnect of routed ws4_pvt_macro,
driven ONLY by (clk, rst, w_load, w_in[3:0], a[15:0]) with ZERO external pulse sources.

Supports:
  - Standard corners: FF (1.95V, -40C), TT (1.80V, 25C), SS (1.40V, -40C)
  - Intermediate ("between-corner") PVT points: TT 1.75V/1.85V/100C, FF 1.85V, SS 1.52V/1.60V
  - Skewed P/N corners: FS (nfet=ff, pfet=ss), SF (nfet=ss, pfet=ff)
  - Differential OCV (+-25 mV Vth shift between datapath and replica spine)
  - Wire RC scaling (0.8x, 1.0x, 1.2x)
  - Arbitrary per-cycle clock schedules (constant, single slow clock, or dynamic pause/ramp)
"""

import argparse
from collections import defaultdict
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from surfing.extracted import network
from surfing.reference import hd
from surfing.single_rail import check as sr_check, map as mapper, spice as sr_spice
from surfing.single_rail.corners import scale_spef
from surfing.tile.trace import payload_sha256, read_raw
from surfing.wires.report import digest, extract
from ws4.build import ROOT

# Directed stress stream (all-zero, all-max, 511<->512 10-bit carry flips, repeats, random).
WORDS = [
    0x0000_0000,  # 0
    0xFFFF_FFFF,  # 900
    0x16FF_1AFF,  # 511
    0x26FF_1AFF,  # 512 (all 10 sum bits flip)
    0x16FF_1AFF,  # 511 (reverse flip)
    0xFFFF_FFFF,  # 900
    0x7E3B_D4A9,
    0xC81F_92E6,
]

POWER_PINS = dict(VGND="0", VNB="0", VPB="vdd", VPWR="vdd")


def stage_split_models(dest, n_corner, p_corner, kinds, *, ocv_dvth=0.0):
    """Stage BSIM4 models allowing independent NMOS/PMOS corners (TT/FF/SS/FS/SF) and OCV Vth shifts."""
    available = set(hd.fetch())
    for kind in kinds - available - {"conb_1"}:
        checksum = sr_spice.EXTRA[kind]
        fname = hd.PREFIX + kind + ".spice"
        path = hd.CACHE / fname
        if not path.exists():
            raise FileNotFoundError(f"missing cached cell SPICE: {path}")
        if hd.digest(path) != checksum:
            raise ValueError(f"checksum mismatch for {path}")

    # Copy base corner files for NMOS (n_corner) and PMOS (p_corner) from build/surfing/models.
    models_dir = ROOT / "build/surfing/models"
    (dest / "lod.spice").write_bytes((models_dir / "lod.spice").read_bytes())
    model_lines = [
        '.include "lod.spice"',
        ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
    ]
    for dev, corner in (("sky130_fd_pr__nfet_01v8", n_corner),
                        ("sky130_fd_pr__pfet_01v8", p_corner)):
        c_file = f"{dev}__{corner}.corner.spice"
        m_file = f"{dev}__mismatch.corner.spice"
        p_file = f"{dev}__{corner}.pm3.spice"
        (dest / c_file).write_bytes((models_dir / c_file).read_bytes())
        (dest / m_file).write_bytes((models_dir / m_file).read_bytes())
        raw = (models_dir / p_file).read_text()
        header, wrapper = raw.split(".subckt ")
        _, defs = wrapper.split(".model ", 1)
        defs = defs.split(".ends ")[0].replace("sqrt(l*w*mult)", "1")
        params = (models_dir / c_file).read_text().split(".include")[0]
        mismatch = (models_dir / m_file).read_text()
        model_lines.extend([params, mismatch, header, ".model " + defs])
    model_lines.append(hd.hvt_models(p_corner))
    (dest / "models.spice").write_text("\n".join(model_lines) + "\n")

    geometry = json.loads((hd.HERE.parent / "area/hd.json").read_text())["cells"]
    geometry.update(sr_spice.CARRY_GEOMETRY)

    def build_subckts(suffix="", dvth=0.0):
        parts = []
        ports = {}
        for kind in sorted(kinds):
            if kind == "conb_1":
                ports[kind] = ["HI", "LO", "VGND", "VNB", "VPB", "VPWR"]
                parts.append(f".subckt conb_1{suffix} HI LO VGND VNB VPB VPWR\n"
                             "Rhi HI VPWR 1\nRlo LO VGND 1\n.ends\n")
                continue
            if kind == "dlxtp_1":
                p, text = sr_spice.translate_latch()
            else:
                p, text = hd.translate(kind, geometry[kind])
            ports[kind] = p
            if suffix:
                text = text.replace(f".subckt {kind} ", f".subckt {kind}{suffix} ", 1)
            if dvth != 0.0:
                # Positive dvth slows both NMOS (+dvth) and PMOS (-dvth in SPICE Vth0 sign?
                # In BSIM4, delvto adds directly to Vth: +delvto raises NMOS Vth (slower)
                # and -delvto makes PMOS Vth more negative (slower)!).
                out_lines = []
                for line in text.splitlines():
                    if line.startswith("M") and "nfet_01v8__model" in line:
                        line += f" delvto={dvth:+.6g}"
                    elif line.startswith("M") and "pfet_01v8" in line:
                        line += f" delvto={-dvth:+.6g}"
                    out_lines.append(line)
                text = "\n".join(out_lines) + "\n"
            parts.append(text)
        return ports, "\n".join(parts)

    if ocv_dvth == 0.0:
        ports, body = build_subckts()
        (dest / "hd.spice").write_text(body)
    else:
        # Emit _dp (datapath: +ocv_dvth) and _rep (replica/chopper: -ocv_dvth).
        # Positive ocv_dvth slows datapath and speeds up replica (worst-case setup stress);
        # negative ocv_dvth speeds up datapath and slows replica (worst-case hold stress).
        ports, dp_body = build_subckts("_dp", +ocv_dvth)
        _, rep_body = build_subckts("_rep", -ocv_dvth)
        (dest / "hd.spice").write_text(dp_body + "\n" + rep_body)
    return ports


def parse_routed_macro(macro_dir):
    """Read mapped.json + cells.tsv to extract the complete routed macro netlist."""
    top = json.loads((macro_dir / "mapped.json").read_text())["modules"]["ws4_pvt_macro"]
    cells = {}
    for line in (macro_dir / "cells.tsv").read_text().splitlines():
        name, master, area = line.split("\t")
        short = master.removeprefix(mapper.PREFIX)
        if short.startswith(("tap", "fill", "decap", "diode")):
            continue
        cells[name] = (short, float(area))
    if set(cells) != set(top["cells"]):
        raise ValueError(f"cells.tsv vs mapped.json mismatch: {set(cells) ^ set(top['cells'])}")

    # Map every Yosys bit integer to a canonical net name (port name or net_N).
    bit_to_net = {}
    port_bits = {}
    for pname, pinfo in top["ports"].items():
        bits = pinfo["bits"]
        port_bits[pname] = (pinfo["direction"], bits)
        for idx, bit in enumerate(bits):
            name = pname if len(bits) == 1 else f"{pname}_{idx}"
            bit_to_net[bit] = name

    nets = defaultdict(dict)
    for pname, (direction, bits) in port_bits.items():
        for idx, bit in enumerate(bits):
            nname = pname if len(bits) == 1 else f"{pname}_{idx}"
            # Macro input ports are drivers ("output" into internal net), outputs are loads ("input").
            nets[nname][nname] = "output" if direction == "input" else "input"

    cell_list = []
    for cname, cinfo in sorted(top["cells"].items()):
        kind, _ = cells[cname]
        pins = {}
        for pin, (bit,) in cinfo["connections"].items():
            nname = bit_to_net.setdefault(bit, f"n_{bit}")
            pins[pin] = nname
            pdir = cinfo["port_directions"].get(pin, "input")
            nets[nname][f"{cname}:{pin}"] = pdir
        cell_list.append(dict(name=cname, type=kind, pins=pins))

    total_area = sum(a for _, a in cells.values())
    return cell_list, dict(nets), port_bits, total_area


def _wiring_full(spef_text, expected_nets):
    """Extract coupled RC wiring for every signal net in ws4_pvt_macro."""
    # OpenROAD SPEF uses escaped bracket indices like a\[0\] -> normalize to a_0.
    spef = re.sub(r"\\\[(\d+)\\\]", r"_\1", spef_text)
    spef = re.sub(r"\[(\d+)\]", r"_\1", spef)
    head, *sections = spef.split("\n*D_NET ")
    name_map = dict(re.findall(r"^(\*\d+)\s+(\S+)$", head, re.M))
    by_pin = {pin: net for net, pins in expected_nets.items() for pin in pins}
    nets = {}
    for section in sections:
        conn = section.split("\n*CAP\n", 1)[0]
        inst_pins = [f"{name_map[t]}:{p}" for t, p in re.findall(r"^\*I\s+(\*\d+):(\w+)\s+", conn, re.M)]
        port_pins = [name_map.get(t, t) for t in re.findall(r"^\*P\s+(\S+)\s+", conn, re.M)]
        local = {by_pin[p] for p in inst_pins + port_pins if p in by_pin}
        if not local:
            continue
        if len(local) != 1:
            raise ValueError(f"shorted SPEF net across {local}")
        key, = local
        net_name = name_map[conn.split()[0]]
        net_pins = dict(expected_nets[key])
        for p in inst_pins + port_pins:
            if p not in net_pins:
                net_pins[p] = "input"
        nets[net_name] = net_pins
    if len(nets) != len(expected_nets):
        # Allow tie-unused pins if any, otherwise fail loudly!
        found_pins = {p for pins in nets.values() for p in pins}
        missing = [k for k, pins in expected_nets.items() if not (set(pins) & found_pins)]
        if missing:
            raise ValueError(f"missing {len(missing)} SPEF nets: {missing[:8]}")

    node_names = {}
    for pins in nets.values():
        for pin in pins:
            node_names[pin] = pin.lower() if ":" not in pin else "pin_" + pin.replace(":", "_").lower()
    lines, stats = network.wires(dict(nets=nets), spef, node_names, coupled=True)
    return node_names, lines, stats


def pwl(name, node, initial, edges, slew_ps, vdd):
    pts = [f"0 {initial * vdd:g}"]
    prev = initial
    for t, val in edges:
        if val == prev:
            continue
        pts.append(f"{t - slew_ps/2:.15g}p {prev * vdd:g} {t + slew_ps/2:.15g}p {val * vdd:g}")
        prev = val
    return f"V{name} {node} 0 PWL(" + "\n+ ".join(pts) + ")"


def is_replica_cell(name):
    return name.startswith(("reg_rep_", "reg_chop", "reg_e0_", "reg_e1_", "reg_g1_", "reg_wslot_", "u_cg", "u_enl"))


def run_case(
    macro_dir,
    out_dir,
    *,
    n_corner="tt",
    p_corner="tt",
    vdd=1.80,
    temp_c=25,
    periods_ps=None,
    rc_scale=1.0,
    ocv_dvth=0.0,
    words=None,
    step_ps=None,
    slew_clk_ps=80.0,
    slew_data_ps=30.0,
    load_ff=12.0,
):
    """Run one full-macro coupled-RC ngspice transient and check every output bit and pulse."""
    macro_dir = Path(macro_dir).resolve()
    out_dir = Path(out_dir).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    word_list = WORDS if words is None else list(words)
    # Build per-cycle clock edges:
    #   4 reset + weight-load cycles (w_load=1, rst=1)
    #   len(word_list) active launch cycles (rst=0, w_load=0)
    #   4 drain cycles (rst=0, w_load=0) so all DOT_CYCLES=3 outputs emerge cleanly!
    n_rst = 4
    n_drain = 4
    n_cycles = n_rst + len(word_list) + n_drain
    if isinstance(periods_ps, (int, float)):
        cyc_periods = [float(periods_ps)] * n_cycles
    else:
        cyc_periods = [float(periods_ps[i % len(periods_ps)]) for i in range(n_cycles)]
    if step_ps is None:
        min_p = min(cyc_periods)
        step_ps = max(4, min(25, int(round(min_p / 320.0))))

    # Launch rising edges t_rise[c] for c = 0 .. n_cycles.
    t0 = 300.0
    t_rise = [t0]
    for p in cyc_periods:
        t_rise.append(t_rise[-1] + p)
    stop_ps = t_rise[-1] + cyc_periods[-1] * 0.6

    # Pick fixed stationary weights from first word's upper 16 bits? Better: load exact w[15:0]
    # matching each word's upper half? Wait: in WS mode, w_q is stationary during a burst!
    # Wait: WORDS packs a=low16, b=high16; load weights from 0xE7B5 (rich mix of bits 0..15)
    # OR let w_load load 0xFFFF during reset AND also vary activations across all 8 WORDS (low16),
    # plus test a second weight reload? Simpler & cleaner: load stationary W = 0xF7B3 (4 weights:
    # 3, 11, 7, 15 -> exercises carry propagation 0..900, 511->512, etc.!) or W = 0xFFFF (all 15s)
    # Wait: with W = 0xFFFF (w0=w1=w2=w3=15), a=0x0000 gives 0, a=0xFFFF gives 900,
    # a=0x7F7F -> 15*(15+7+15+7)=660, and we can even choose exact activations for 511/512!
    # Wait: 511 is not divisible by 15; with W = 0x1AFF (w0=15, w1=15, w2=10, w3=1),
    # a=0x16FF -> 15*15 + 15*15 + 10*6 + 1*1 = 225+225+60+1 = 511!!
    # a=0x26FF -> 15*15 + 15*15 + 10*6 + 1*2 = 512!! (ALL 10 SUM BITS FLIP!)
    # a=0x0000 -> 0! a=0xFFFF -> 15*(15+15+10+1) = 615!
    # Let's use W = 0x1AFF (loaded nibble-by-nibble during the 4 reset cycles: 1, A, F, F)
    # and activations that include 0, 511, 512, 511, max, repeats, and random!
    weights = 0x1AFF
    acts = [
        0x0000,  # sum = 0
        0xFFFF,  # sum = 615
        0x16FF,  # sum = 511 (0b01_1111_1111)
        0x26FF,  # sum = 512 (0b10_0000_0000 -> all 10 bits flip!)
        0x16FF,  # sum = 511 (reverse 10-bit flip!)
        0xFFFF,  # sum = 615 (repeat)
        0x7E3B,  # 15*11 + 15*3 + 10*14 + 1*7 = 165+45+140+7 = 357
        0xC81F,  # 15*15 + 15*1 + 10*8 + 1*12 = 225+15+80+12 = 332
    ] if words is None else [w & 0xFFFF for w in word_list]

    def dot4_ws(a16, w16):
        return sum(((a16 >> (4 * r)) & 0xF) * ((w16 >> (4 * r)) & 0xF) for r in range(4))

    expected_dots = [dot4_ws(a16, weights) for a16 in acts]

    cell_list, expected_nets, _, total_area = parse_routed_macro(macro_dir)
    spef_text = (macro_dir / "routed.spef").read_text()
    if rc_scale != 1.0:
        spef_text = scale_spef(spef_text, rc_scale)
    node_names, wire_lines, wire_stats = _wiring_full(spef_text, expected_nets)

    kinds = {c["type"] for c in cell_list}
    ports = stage_split_models(out_dir, n_corner, p_corner, kinds, ocv_dvth=ocv_dvth)

    # Build clock, rst, w_load, w_in[3:0], a[15:0] PWL waveforms.
    # Synchronous inputs transition at mid-low phase (0.35 * period BEFORE each rising edge)
    # so they settle well before clk rises even at slow/fast corners!
    clk_edges = []
    for c in range(n_cycles):
        clk_edges.append((t_rise[c], 1))
        clk_edges.append((t_rise[c] + 0.5 * cyc_periods[c], 0))
    clk_edges.append((t_rise[n_cycles], 1))

    rst_edges = [(t_rise[n_rst] - 0.35 * cyc_periods[n_rst - 1], 0)]
    wload_edges = [(t_rise[n_rst] - 0.35 * cyc_periods[n_rst - 1], 0)]

    # Shift weights MSB-nibble first so after 4 shifts w_q == weights (0x1AFF):
    # cycle 0: w_in = 0x1, cycle 1: 0xA, cycle 2: 0xF, cycle 3: 0xF.
    win_seq = [(weights >> (12 - 4 * c)) & 0xF for c in range(4)] + [0] * (n_cycles - 4)
    a_seq = [0] * n_rst + acts + [acts[-1]] * n_drain

    src_lines = [
        pwl("clk", node_names["clk"], 0, clk_edges, slew_clk_ps, vdd),
        pwl("rst", node_names["rst"], 1, rst_edges, slew_data_ps, vdd),
        pwl("w_load", node_names["w_load"], 1, wload_edges, slew_data_ps, vdd),
    ]
    for b in range(4):
        edges = []
        for c in range(1, n_cycles):
            t_chg = t_rise[c] - 0.35 * cyc_periods[c - 1]
            edges.append((t_chg, (win_seq[c] >> b) & 1))
        src_lines.append(pwl(f"w_in_{b}", node_names[f"w_in_{b}"], (win_seq[0] >> b) & 1, edges, slew_data_ps, vdd))
    for b in range(16):
        edges = []
        for c in range(1, n_cycles):
            t_chg = t_rise[c] - 0.35 * cyc_periods[c - 1]
            edges.append((t_chg, (a_seq[c] >> b) & 1))
        src_lines.append(pwl(f"a_{b}", node_names[f"a_{b}"], (a_seq[0] >> b) & 1, edges, slew_data_ps, vdd))

    # Instantiate all 500+ cells with optional differential OCV subcircuit suffix.
    inst_lines = []
    for c in cell_list:
        cname, kind, cpins = c["name"], c["type"], c["pins"]
        subckt = kind
        if ocv_dvth != 0.0:
            subckt = kind + ("_rep" if is_replica_cell(cname) else "_dp")
        conns = [POWER_PINS[p] if p in POWER_PINS else node_names[f"{cname}:{p}"] for p in ports[kind]]
        inst_lines.append(f"X{cname} " + " ".join(conns) + f" {subckt}")

    # Output loads on dot_q[9:0] and w_out[3:0].
    load_lines = [f"Cdot{b} {node_names[f'dot_q_{b}']} 0 {load_ff:g}f" for b in range(10)]
    load_lines += [f"Cwout{b} {node_names[f'w_out_{b}']} 0 {load_ff:g}f" for b in range(4)]

    # Save output pins + key internal pulse/control nodes + supply current.
    dot_nodes = [node_names[f"dot_q_{b}"] for b in range(10)]
    wout_nodes = [node_names[f"w_out_{b}"] for b in range(4)]
    probe_nodes = [
        node_names["clk"],
        node_names["u_clkroot:Y"],
        node_names["u_cg:X"],
        node_names["reg_e0_drv0:Y"],
        node_names["reg_e1_drv:Y"],
        node_names["reg_g1_drv_0_lo:Y"],
        node_names["reg_g1_drv_1_lo:Y"],
        node_names["reg_g1_drv_2_lo:Y"],
        node_names["reg_wslot_s0:Q"],
        node_names["reg_wslot_s1:Q"],
        node_names["reg_wslot_s2:Q"],
    ]
    saves = ["i(vdd)"] + [f"v({n})" for n in dict.fromkeys(dot_nodes + wout_nodes + probe_nodes)]

    deck = "\n".join([
        f"Routed ws4_pvt_macro ({n_corner}/{p_corner}, {vdd}V, {temp_c}C, rc={rc_scale}, ocv={ocv_dvth:+.3f}V)",
        ".option scale=1u klu method=gear",
        f".temp {temp_c}",
        '.include "models.spice"',
        '.include "hd.spice"',
        f"Vdd vdd 0 {vdd}",
        *src_lines,
        *inst_lines,
        *wire_lines,
        *load_lines,
        ".save " + " ".join(saves),
        ".control",
        f"tran {step_ps}p {stop_ps:.15g}p 0 {step_ps}p",
        "write trace.raw",
        "quit",
        ".endc",
        ".end",
        "",
    ])
    (out_dir / "run.sp").write_text(deck)

    # Run ngspice sequentially under the shared spice lock.
    locks = ROOT / "build/surfing"
    locks.mkdir(parents=True, exist_ok=True)
    with (locks / "spice.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        proc = subprocess.run(
            ["ngspice", "-b", "-o", "ngspice.log", "run.sp"],
            cwd=out_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        if proc.returncode or not (out_dir / "trace.raw").exists():
            log_tail = (out_dir / "ngspice.log").read_text()[-1200:] if (out_dir / "ngspice.log").exists() else proc.stdout[-1200:]
            raise RuntimeError(f"ngspice failed in {out_dir}:\n{log_tail}")

    time, volts = read_raw(out_dir / "trace.raw", stop_ps)

    # Check every output word at edge n_rst + i + 3 (DOT_CYCLES = 3), sampled just BEFORE
    # the following edge (i.e. 0.75 * period after capture edge, when dq_* Q is settled!).
    # Wait: capture edge for launch i (which launched at edge c = n_rst + i) is edge c + 3!
    # So dot_q updates shortly after t_rise[c + 3] and holds steady through t_rise[c + 4].
    errors = []
    observed_dots = []
    w_out_expected = (weights >> 12) & 0xF
    w_out_obs = sr_check.output_word(time, volts, t_rise[n_rst] + 0.7 * cyc_periods[n_rst], vdd, wout_nodes)
    if w_out_obs != w_out_expected:
        errors.append(dict(kind="w_out", expected=w_out_expected, observed=w_out_obs))

    for i, exp in enumerate(expected_dots):
        cap_edge = n_rst + i + 3
        t_sample = t_rise[cap_edge] + 0.75 * cyc_periods[cap_edge]
        obs = sr_check.output_word(time, volts, t_sample, vdd, dot_nodes)
        observed_dots.append(obs)
        if obs != exp:
            # Also sample raw voltages for clear failure diagnostics!
            import numpy as np
            vs = [round(float(np.interp(t_sample, time, volts[n])), 3) for n in dot_nodes]
            errors.append(dict(kind="dot_q", launch=i, edge=cap_edge, t_ps=round(t_sample, 1),
                               expected=exp, observed=obs, voltages=vs))

    # Measure internal E0 / E1 / g1_0..2 pulse peaks, counts, and rail integrity!
    from surfing.tile.trace import edges as find_edges
    e0_v = volts[node_names["reg_e0_drv0:Y"]]
    e1_v = volts[node_names["reg_e1_drv:Y"]]
    g1_peaks = [round(float(max(volts[node_names[f"reg_g1_drv_{m}_lo:Y"]])), 4) for m in range(3)]
    e0_peak = round(float(max(e0_v)), 4)
    e1_peak = round(float(max(e1_v)), 4)
    e0_ed = find_edges(time, e0_v, 0.5 * vdd)
    e1_ed = find_edges(time, e1_v, 0.5 * vdd)
    g1_counts = [len(find_edges(time, volts[node_names[f"reg_g1_drv_{m}_lo:Y"]], 0.5 * vdd)["rise_ps"]) for m in range(3)]
    e0_widths = [round(f - r, 1) for r, f in zip(e0_ed["rise_ps"], e0_ed["fall_ps"])]
    e1_widths = [round(f - r, 1) for r, f in zip(e1_ed["rise_ps"], e1_ed["fall_ps"])]
    if min(e0_peak, e1_peak, *g1_peaks) < 0.90 * vdd:
        errors.append(dict(kind="weak_pulse", e0_peak=e0_peak, e1_peak=e1_peak, g1_peaks=g1_peaks, limit=round(0.9 * vdd, 4)))
    if sum(g1_counts) != len(e1_ed["rise_ps"]):
        errors.append(dict(kind="g1_glitch", g1_counts=g1_counts, e1_count=len(e1_ed["rise_ps"])))

    # Integrate VDD energy over the steady-state active launches (launches 3 .. len-1).
    occ_edges = t_rise[n_rst + 3 : n_rst + len(acts) + 1]
    draw = sr_check.energy(time, volts["i(vdd)"], vdd, occ_edges)
    occ_pj = round(sum(draw["root_intervals_pj"]) / len(draw["root_intervals_pj"]), 4) if draw["root_intervals_pj"] else None

    result = dict(
        verdict="pass" if not errors else "fail",
        n_corner=n_corner, p_corner=p_corner, vdd=vdd, temp_c=temp_c,
        rc_scale=rc_scale, ocv_dvth_v=ocv_dvth,
        periods_ps=cyc_periods[:len(acts) + n_rst],
        expected_dots=expected_dots,
        observed_dots=observed_dots,
        w_out=dict(expected=w_out_expected, observed=w_out_obs),
        e0_peak_v=e0_peak, e1_peak_v=e1_peak, g1_peaks_v=g1_peaks,
        e0_min_width_ps=min(e0_widths) if e0_widths else None,
        e1_min_width_ps=min(e1_widths) if e1_widths else None,
        g1_pulse_counts=g1_counts,
        occupied_pj_per_dot=occ_pj,
        occupied_pj_per_mac=round(occ_pj / 4.0, 4) if occ_pj is not None else None,
        cell_area_um2=round(total_area, 3),
        wire_stats=wire_stats,
        errors=errors,
        samples_sha256=payload_sha256(out_dir / "trace.raw"),
    )
    (out_dir / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    p_str = f"{periods_ps}ps" if isinstance(periods_ps, (int, float)) else "var"
    print(f"[{result['verdict'].upper():4s}] {n_corner}/{p_corner} {vdd:.2f}V {temp_c:4d}C rc={rc_scale:g} "
          f"ocv={ocv_dvth:+.3f}V T={p_str:8s} | {sum(a==b for a,b in zip(expected_dots, observed_dots))}/{len(expected_dots)} dots | "
          f"E0/E1={e0_peak:.2f}/{e1_peak:.2f}V | {occ_pj} pJ/dot ({result['occupied_pj_per_mac']} pJ/MAC)"
          + (f" | ERR={errors[:2]}" if errors else ""), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macro", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--n-corner", default="tt", choices=("tt", "ff", "ss"))
    parser.add_argument("--p-corner", default="tt", choices=("tt", "ff", "ss"))
    parser.add_argument("--vdd", type=float, default=1.80)
    parser.add_argument("--temp", type=int, default=25)
    parser.add_argument("--period-ps", type=float, nargs="+", default=[1800.0])
    parser.add_argument("--rc", type=float, default=1.0)
    parser.add_argument("--ocv-dvth", type=float, default=0.0)
    args = parser.parse_args()
    per = args.period_ps[0] if len(args.period_ps) == 1 else args.period_ps
    res = run_case(
        args.macro, args.out,
        n_corner=args.n_corner, p_corner=args.p_corner,
        vdd=args.vdd, temp_c=args.temp, periods_ps=per,
        rc_scale=args.rc, ocv_dvth=args.ocv_dvth,
    )
    if res["verdict"] != "pass":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
