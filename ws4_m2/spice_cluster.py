"""Coupled-RC ngspice transistor-level verification of the routed 4-macro ws4_m2_cluster.

Simulates:
  - Full ws4_m2_gen with gen/routed.spef coupled RC on Vdd_gen
  - Full top-level cluster4 CTS (3x clkbuf_4) + full cluster4/routed.spef coupled RC
    for clk, clknet_*, rst, wave0, wave1, wtog, rtog on Vdd_cts
  - Full outer dot macro u_dot_0 with dot/routed.spef coupled RC on Vdd_dot
  - Exact BSIM4 input-stage receiver transistors for sibling macros u_dot_1..3 at their real
    cluster4/routed.spef tap nodes (exact nonlinear PVT-dependent Miller gate loads) on Vdd_sib

Driven ONLY by (clk, rst, w_load, w_in[3:0], a[15:0]) with ZERO external pulse generators.
Check dot_q before and after the local read edge (n+3 or n+5 for the
fast shell). The settling margin excludes external shell logic.
"""

import argparse
from array import array
from collections import defaultdict
import fcntl
import json
from math import isfinite
from pathlib import Path
import re
import shutil
import subprocess

import numpy as np

from surfing.extracted import network
from surfing.single_rail import check as sr_check, map as mapper
from surfing.single_rail.corners import scale_spef
from surfing.tile.trace import edges as find_edges, payload_sha256
from ws4.build import ROOT
from ws4_pvt.spice_pvt import pwl, stage_split_models


def _read_raw_multi(path, stop_ps):
    """Read binary ngspice trace supporting multiple supply currents i(vdd_*)."""
    with Path(path).open("rb") as f:
        header = {}
        for row in f:
            key, value = row.decode("ascii").strip().split(":", 1)
            header[key] = value.strip()
            if key == "Variables":
                break
        count, points = int(header["No. Variables"]), int(header["No. Points"])
        if header["Flags"] != "real" or header["Plotname"] != "Transient Analysis":
            raise ValueError(f"unexpected plot in {path}")
        cols = []
        for j in range(count):
            index, var, kind = f.readline().decode("ascii").split()
            want = "current" if var.startswith("i(") else "voltage" if j else "time"
            if int(index) != j or kind != want:
                raise ValueError(f"bad variable {var} ({kind}) in {path}")
            cols.append(var if kind == "current" else var.removeprefix("v(").removesuffix(")"))
        if len(set(cols)) != count or cols[0] != "time" or f.readline() != b"Binary:\n":
            raise ValueError(f"bad binary header in {path}")
        data = array("d")
        data.fromfile(f, count * points)
        if f.read(1) or not all(map(isfinite, data)):
            raise ValueError(f"unexpected payload in {path}")
    time = [1e12 * t for t in data[::count]]
    if (len(time) < 2 or time[0] != 0 or abs(time[-1] - stop_ps) > 0.001 or
            any(y <= x for x, y in zip(time, time[1:]))):
        raise ValueError(f"bad transient time span in {path}")
    return time, {var: data[j::count] for j, var in enumerate(cols) if j}

WEIGHTS = 0x1AFF
ACTS = [
    0x0000,  # 0
    0xFFFF,  # 615
    0x16FF,  # 511 (0b01_1111_1111)
    0x26FF,  # 512 (0b10_0000_0000 -> all 10 bits flip!)
    0x16FF,  # 511 (reverse 10-bit flip!)
    0xFFFF,  # 615
    0x7E3B,  # 357
    0xC81F,  # 332
]


def _dot4_ws(a16, w16):
    return sum(((a16 >> (4 * r)) & 0xF) * ((w16 >> (4 * r)) & 0xF) for r in range(4))


def _parse_block(block_dir, top_name):
    """Parse mapped.json + cells.tsv for one routed hard macro (ws4_m2_gen or ws4_m2_dot)."""
    top = json.loads((block_dir / "mapped.json").read_text())["modules"][top_name]
    cells = {}
    for line in (block_dir / "cells.tsv").read_text().splitlines():
        name, master, area = line.split("\t")
        short = master.removeprefix(mapper.PREFIX)
        if short.startswith(("tap", "fill", "decap", "diode")):
            continue
        cells[name] = (short, float(area))
    if set(cells) != set(top["cells"]):
        raise ValueError(f"{top_name} cells.tsv vs mapped.json mismatch: {set(cells) ^ set(top['cells'])}")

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
    return cell_list, dict(nets), sum(a for _, a in cells.values())


def _prefix_wires(raw_lines, prefix, keep_nodes):
    """Prefix element names and all internal RC nodes (everything not in keep_nodes or ground '0')."""
    keep = set(keep_nodes) | {"0"}
    prefixed = []
    for line in raw_lines:
        toks = line.split()
        toks[0] = toks[0][0] + f"{prefix}_" + toks[0][1:]
        for idx in (1, 2):
            if toks[idx] not in keep:
                toks[idx] = f"{prefix}_{toks[idx]}"
        prefixed.append(" ".join(toks))
    return prefixed


def _extract_block_wires(spef_text, expected_nets, prefix, port_overrides):
    """Extract coupled RC network for a macro, prefixing all internal nodes with `prefix`."""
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
            raise ValueError(f"{prefix} shorted SPEF net across {local}")
        key, = local
        net_name = name_map[conn.split()[0]]
        net_pins = dict(expected_nets[key])
        for p in inst_pins + port_pins:
            if p not in net_pins:
                net_pins[p] = "input"
        nets[net_name] = net_pins

    node_names = {}
    for pins in nets.values():
        for pin in pins:
            if ":" not in pin and pin in port_overrides:
                node_names[pin] = port_overrides[pin]
            else:
                node_names[pin] = f"{prefix}_" + pin.replace(":", "_").lower()
    raw_lines, stats = network.wires(dict(nets=nets), spef, node_names, coupled=True)
    prefixed = _prefix_wires(raw_lines, prefix, node_names.values())
    return node_names, prefixed, stats


def _extract_top_shared_wires(spef_text, routed_v_text):
    """Extract top-level coupled RC for clk, CTS nets, rst, wave0, wave1, wtog, rtog."""
    # Parse CTS clkbuf instances from cluster4/routed.v.
    cts_cells = []
    for m in re.finditer(
        r"sky130_fd_sc_hd__(\w+)\s+(\w+)\s*\(\.A\((\w+)\),\s*\.X\((\w+)\)\);",
        routed_v_text,
    ):
        cts_cells.append(dict(type=m.group(1), name=m.group(2), A=m.group(3), X=m.group(4)))

    # Map macro clk connections from cluster4/routed.v.
    macro_clk = {}
    for m in re.finditer(r"ws4_m2_(?:dot|gen)\s+(u_\w+)\s*\(\.clk\((\w+)\)", routed_v_text):
        macro_clk[m.group(1)] = m.group(2)

    shared_nets = {
        "clk": {"clk": "output"},
        "rst": {"rst": "output", "u_gen:rst": "input"},
        "wave0": {"u_gen:wave0": "output", **{f"u_dot_{c}:wave0": "input" for c in range(4)}},
        "wave1": {"u_gen:wave1": "output", **{f"u_dot_{c}:wave1": "input" for c in range(4)}},
        "wtog": {"u_gen:wtog": "output", **{f"u_dot_{c}:wtog": "input" for c in range(4)}},
        "rtog": {"u_gen:rtog": "output", **{f"u_dot_{c}:rtog": "input" for c in range(4)}},
    }
    for c in cts_cells:
        shared_nets.setdefault(c["A"], {})[f"{c['name']}:A"] = "input"
        shared_nets.setdefault(c["X"], {})[f"{c['name']}:X"] = "output"
    for inst, net in macro_clk.items():
        shared_nets.setdefault(net, {})[f"{inst}:clk"] = "input"

    # Filter top-level SPEF to shared_nets; any coupling cap to an unsimulated top-level net
    # (e.g. a[*]/w_in[*] of sibling macros) is grounded so 100% of total wire capacitance is preserved.
    head, *sections = spef_text.split("\n*D_NET ")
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

    kept_sections = []
    for section in sections:
        lines = section.splitlines()
        net = _resolve(lines[0].split()[0])
        if net not in shared_nets:
            continue
        out_lines = [lines[0]]
        in_cap = False
        for row in lines[1:]:
            f = row.split()
            if not f:
                out_lines.append(row)
                continue
            if f[0].startswith("*") and f[0] not in ("*I", "*P"):
                in_cap = (f[0] == "*CAP")
                out_lines.append(row)
                continue
            if in_cap and len(f) == 4:
                # 2-pin coupling cap: keep coupled if both endpoints belong to shared_nets, else ground net's pin.
                n1, n2 = _owner(_resolve(f[1])), _owner(_resolve(f[2]))
                if n1 is not None and n2 is not None:
                    out_lines.append(row)
                elif n1 == net:
                    out_lines.append(f"{f[0]} {f[1]} {f[3]}")
                elif n2 == net:
                    out_lines.append(f"{f[0]} {f[2]} {f[3]}")
                continue
            out_lines.append(row)
        kept_sections.append("\n".join(out_lines))
    filtered_spef = head + "\n*D_NET " + "\n*D_NET ".join(kept_sections)

    node_names = {}
    for pins in shared_nets.values():
        for pin in pins:
            node_names[pin] = "top_" + pin.replace(":", "_").lower()
    raw_lines, stats = network.wires(dict(nets=shared_nets), filtered_spef, node_names, coupled=True)
    prefixed = _prefix_wires(raw_lines, "top", node_names.values())
    return cts_cells, node_names, prefixed, stats


def _emit_sibling_receivers(c_idx, top_nodes, ports, subckt_fn, rail="vdd_sib", *, chop0="nand2_2"):
    """Instantiate exact BSIM4 input-stage receiver cells of u_dot_{c_idx} on shared cluster nets."""
    p = f"sib{c_idx}"
    pw = dict(VGND="0", VNB="0", VPB=rail, VPWR=rail)

    def inst(name, kind, pin_map, is_rep=True):
        conns = [pw[k] if k in pw else pin_map[k] for k in ports[kind]]
        return f"X{p}_{name} " + " ".join(conns) + f" {subckt_fn(kind, is_rep)}"

    n_clk = top_nodes[f"u_dot_{c_idx}:clk"]
    n_w0 = top_nodes[f"u_dot_{c_idx}:wave0"]
    n_w1 = top_nodes[f"u_dot_{c_idx}:wave1"]
    n_wt = top_nodes[f"u_dot_{c_idx}:wtog"]
    n_rt = top_nodes[f"u_dot_{c_idx}:rtog"]

    lines = [
        inst("clkinv", "clkinv_4", dict(A=n_clk, Y=f"{p}_clkn"), is_rep=False),
        f"C{p}_clkn {p}_clkn 0 18f",
        inst("ch0_0", "xnor2_1", dict(A=n_w0, B="0", Y=f"{p}_ch0"), is_rep=True),
        inst("ch0_g", chop0, dict(A=n_w0, B=rail, Y=f"{p}_e0n"), is_rep=True),
        f"C{p}_ch0 {p}_ch0 0 6f",
        f"C{p}_e0n {p}_e0n 0 14f",
        inst("ch1_0", "xnor2_1", dict(A=n_w1, B="0", Y=f"{p}_ch1"), is_rep=True),
        inst("ch1_g", "nand2_2", dict(A=n_w1, B=rail, Y=f"{p}_e1n"), is_rep=True),
        f"C{p}_ch1 {p}_ch1 0 6f",
        f"C{p}_e1n {p}_e1n 0 10f",
        inst("wt_inv", "inv_1", dict(A=n_wt, Y=f"{p}_wtn"), is_rep=True),
        inst("g1_g1", "nand2_2", dict(A="0", B=n_wt, Y=f"{p}_g1n"), is_rep=True),
        f"C{p}_wtn {p}_wtn 0 6f",
        inst("rt_inv", "inv_2", dict(A=n_rt, Y=f"{p}_rtn"), is_rep=True),
        f"C{p}_rtn {p}_rtn 0 18f",
    ]
    for bit in range(10):
        lines.append(inst(
            f"mux_{bit}", "a22oi_1",
            dict(A1="0", A2=f"{p}_rtn", B1=rail, B2=n_rt, Y=f"{p}_mx{bit}"),
            is_rep=False,
        ))
        lines.append(f"C{p}_mx{bit} {p}_mx{bit} 0 5f")
    return lines


def _is_replica_dot_cell(name):
    return name.startswith(("reg_chop", "reg_fc", "reg_tap", "reg_f0_", "reg_f1_",
                            "reg_e0_", "reg_e1_", "reg_g1_", "reg_wt_", "reg_rt_"))


def run_case(
    root_dir,
    out_dir,
    *,
    n_corner="tt",
    p_corner="tt",
    vdd=1.80,
    temp_c=25,
    periods_ps=2400.0,
    rc_scale=1.0,
    ocv_dvth=0.0,
    step_ps=None,
    slew_clk_ps=80.0,
    slew_data_ps=30.0,
    load_ff=12.0,
):
    """Run one coupled-RC ngspice transient of ws4_m2_cluster (gen + CTS + top RC + u_dot_0 + sib1..3)."""
    root_dir = Path(root_dir).resolve()
    out_dir = Path(out_dir).resolve()
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)

    n_rst = 4
    # The fast shell samples two cycles later, regardless of the compressor cuts.
    config = root_dir / "fast.json"
    spec = json.loads(config.read_text()) if config.exists() else {}
    front = spec["tag_depth"] - 3 if "tag_depth" in spec else spec.get("front_cycles", 0)
    n_drain = 4 + front
    n_cycles = n_rst + len(ACTS) + n_drain
    if isinstance(periods_ps, (int, float)):
        cyc_periods = [float(periods_ps)] * n_cycles
    else:
        cyc_periods = [float(periods_ps[i % len(periods_ps)]) for i in range(n_cycles)]
    if step_ps is None:
        min_p = min(cyc_periods)
        step_ps = max(4, min(25, int(round(min_p / 320.0))))

    t0 = 300.0
    t_rise = [t0]
    for p in cyc_periods:
        t_rise.append(t_rise[-1] + p)
    stop_ps = t_rise[-1] + cyc_periods[-1] * 0.6
    expected_dots = [_dot4_ws(a16, WEIGHTS) for a16 in ACTS]

    gen_cells, gen_nets, gen_area = _parse_block(root_dir / "gen", "ws4_m2_gen")
    dot_cells, dot_nets, dot_area = _parse_block(root_dir / "dot", "ws4_m2_dot")

    def read_spef_scaled(path):
        txt = path.read_text()
        return scale_spef(txt, rc_scale) if rc_scale != 1.0 else txt

    top_spef = read_spef_scaled(root_dir / "cluster4/routed.spef")
    gen_spef = read_spef_scaled(root_dir / "gen/routed.spef")
    dot_spef = read_spef_scaled(root_dir / "dot/routed.spef")

    cts_cells, top_nodes, top_wires, top_stats = _extract_top_shared_wires(
        top_spef, (root_dir / "cluster4/routed.v").read_text(),
    )
    gen_port_map = {
        p: top_nodes[f"u_gen:{p}"] for p in ("clk", "rst", "wave0", "wave1", "wtog", "rtog")
    }
    gen_nodes, gen_wires, gen_stats = _extract_block_wires(gen_spef, gen_nets, "gen", gen_port_map)

    dot_port_map = {
        p: top_nodes[f"u_dot_0:{p}"] for p in ("clk", "wave0", "wave1", "wtog", "rtog")
    }
    dot_nodes, dot_wires, dot_stats = _extract_block_wires(dot_spef, dot_nets, "dot0", dot_port_map)

    kinds = ({c["type"] for c in gen_cells} | {c["type"] for c in dot_cells} | {c["type"] for c in cts_cells})
    ports = stage_split_models(out_dir, n_corner, p_corner, kinds, ocv_dvth=ocv_dvth)

    def subckt_fn(kind, is_rep):
        if ocv_dvth == 0.0:
            return kind
        return kind + ("_rep" if is_rep else "_dp")

    def emit_cells(cell_list, node_map, prefix, rail, rep_fn):
        pw = dict(VGND="0", VNB="0", VPB=rail, VPWR=rail)
        out = []
        for c in cell_list:
            cname, kind = c["name"], c["type"]
            sk = subckt_fn(kind, rep_fn(cname))
            conns = [pw[p] if p in pw else node_map[f"{cname}:{p}"] for p in ports[kind]]
            out.append(f"X{prefix}_{cname} " + " ".join(conns) + f" {sk}")
        return out

    # CTS cells on Vdd_cts (neutral = _dp when ocv != 0; clock tree is common to both gen and dot).
    cts_pw = dict(VGND="0", VNB="0", VPB="vdd_cts", VPWR="vdd_cts")
    cts_insts = []
    for c in cts_cells:
        kind = c["type"]
        sk = subckt_fn(kind, False)
        conns = [cts_pw[p] if p in cts_pw else top_nodes[f"{c['name']}:{p}"] for p in ports[kind]]
        cts_insts.append(f"Xtop_{c['name']} " + " ".join(conns) + f" {sk}")

    gen_insts = emit_cells(gen_cells, gen_nodes, "gen", "vdd_gen", lambda _n: True)
    dot_insts = emit_cells(dot_cells, dot_nodes, "dot0", "vdd_dot", _is_replica_dot_cell)
    sib_insts = []
    chop0 = next(c["type"] for c in dot_cells if c["name"] == "reg_chop0_g")
    for c_idx in (1, 2, 3):
        sib_insts.extend(_emit_sibling_receivers(c_idx, top_nodes, ports, subckt_fn, chop0=chop0))

    # Synchronous input waveforms: clk, rst, w_load, w_in[3:0], a[15:0].
    clk_edges = []
    for c in range(n_cycles):
        clk_edges.append((t_rise[c], 1))
        clk_edges.append((t_rise[c] + 0.5 * cyc_periods[c], 0))
    clk_edges.append((t_rise[n_cycles], 1))

    rst_edges = [(t_rise[n_rst] - 0.35 * cyc_periods[n_rst - 1], 0)]
    wload_edges = [(t_rise[n_rst] - 0.35 * cyc_periods[n_rst - 1], 0)]
    win_seq = [(WEIGHTS >> (12 - 4 * c)) & 0xF for c in range(4)] + [0] * (n_cycles - 4)
    a_seq = [0] * n_rst + ACTS + [ACTS[-1]] * n_drain

    src_lines = [
        pwl("clk", top_nodes["clk"], 0, clk_edges, slew_clk_ps, vdd),
        pwl("rst", top_nodes["rst"], 1, rst_edges, slew_data_ps, vdd),
        pwl("w_load", dot_nodes["w_load"], 1, wload_edges, slew_data_ps, vdd),
    ]
    for b in range(4):
        edges = [(t_rise[c] - 0.35 * cyc_periods[c - 1], (win_seq[c] >> b) & 1) for c in range(1, n_cycles)]
        src_lines.append(pwl(f"w_in_{b}", dot_nodes[f"w_in_{b}"], (win_seq[0] >> b) & 1, edges, slew_data_ps, vdd))
    for b in range(16):
        edges = [(t_rise[c] - 0.35 * cyc_periods[c - 1], (a_seq[c] >> b) & 1) for c in range(1, n_cycles)]
        src_lines.append(pwl(f"a_{b}", dot_nodes[f"a_{b}"], (a_seq[0] >> b) & 1, edges, slew_data_ps, vdd))

    load_lines = [f"Cdot{b} {dot_nodes[f'dot_q_{b}']} 0 {load_ff:g}f" for b in range(10)]
    load_lines += [f"Cwout{b} {dot_nodes[f'w_out_{b}']} 0 {load_ff:g}f" for b in range(4)]

    out_dot_nodes = [dot_nodes[f"dot_q_{b}"] for b in range(10)]
    out_wout_nodes = [dot_nodes[f"w_out_{b}"] for b in range(4)]
    probe_nodes = [
        top_nodes["clk"],
        dot_nodes["u_clkroot:Y"],
        top_nodes["u_dot_0:wave0"],
        top_nodes["u_dot_0:wave1"],
        top_nodes["u_dot_0:wtog"],
        top_nodes["u_dot_0:rtog"],
        dot_nodes["reg_e0_drv0:Y"],
        dot_nodes["reg_e1_drv:Y"],
        dot_nodes["reg_g1_drv_0_lo:Y"],
        dot_nodes["reg_g1_drv_1_lo:Y"],
    ]
    front_nodes = {pin: net for pin, net in dot_nodes.items()
                   if re.fullmatch(r"reg_fc[01]_\d+_drv\d+:Y", pin)}
    if spec.get("variant") == "pulse" and len(front_nodes) != 15:
        raise ValueError("Missing compressor pulse drivers")
    probe_nodes.extend(front_nodes.values())
    saves = [
        "i(vdd_dot)", "i(vdd_gen)", "i(vdd_cts)",
    ] + [f"v({n})" for n in dict.fromkeys(out_dot_nodes + out_wout_nodes + probe_nodes)]

    deck = "\n".join([
        f"Routed ws4_m2_cluster ({n_corner}/{p_corner}, {vdd}V, {temp_c}C, rc={rc_scale}, ocv={ocv_dvth:+.3f}V)",
        ".option scale=1u klu method=gear",
        f".temp {temp_c}",
        '.include "models.spice"',
        '.include "hd.spice"',
        f"Vdd_dot vdd_dot 0 {vdd}",
        f"Vdd_gen vdd_gen 0 {vdd}",
        f"Vdd_cts vdd_cts 0 {vdd}",
        f"Vdd_sib vdd_sib 0 {vdd}",
        *src_lines,
        *cts_insts,
        *gen_insts,
        *dot_insts,
        *sib_insts,
        *top_wires,
        *gen_wires,
        *dot_wires,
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

    time, volts = _read_raw_multi(out_dir / "trace.raw", stop_ps)
    t_arr = np.asarray(time)

    # Measure actual clock insertion delay at u_dot_0/u_clkroot:Y so we sample FF-free dot_q
    # against the local macro clock. The downstream shell is absent here.
    clk_in_edges = find_edges(time, volts[top_nodes["clk"]], 0.5 * vdd)["rise_ps"]
    clk_int_edges = find_edges(time, volts[dot_nodes["u_clkroot:Y"]], 0.5 * vdd)["rise_ps"]
    clk_ins_ps = float(np.median([b - a for a, b in zip(clk_in_edges, clk_int_edges)]))

    errors = []
    observed_setup = []
    observed_hold = []
    min_setup_slack_ps = 1e9

    w_out_expected = (WEIGHTS >> 12) & 0xF
    w_out_obs = sr_check.output_word(time, volts, t_rise[n_rst] + clk_ins_ps + 0.5 * cyc_periods[n_rst], vdd, out_wout_nodes)
    if w_out_obs != w_out_expected:
        errors.append(dict(kind="w_out", expected=w_out_expected, observed=w_out_obs))

    # Sample the selected slot on the tagged capture edge.
    # Verify BOTH setup (at t_cap - 100 ps) AND hold (at t_cap + 80 ps)!
    for i, exp in enumerate(expected_dots):
        cap_edge = n_rst + i + front + 3
        t_cap = t_rise[cap_edge] + clk_ins_ps
        t_su = t_cap - 100.0
        t_ho = t_cap + 80.0
        obs_su = sr_check.output_word(time, volts, t_su, vdd, out_dot_nodes)
        obs_ho = sr_check.output_word(time, volts, t_ho, vdd, out_dot_nodes)
        observed_setup.append(obs_su)
        observed_hold.append(obs_ho)
        if obs_su != exp:
            vs = [round(float(np.interp(t_su, time, volts[n])), 3) for n in out_dot_nodes]
            errors.append(dict(kind="dot_q_setup", launch=i, edge=cap_edge, t_ps=round(t_su, 1),
                               expected=exp, observed=obs_su, voltages=vs))
        if obs_ho != exp:
            vs = [round(float(np.interp(t_ho, time, volts[n])), 3) for n in out_dot_nodes]
            errors.append(dict(kind="dot_q_hold", launch=i, edge=cap_edge, t_ps=round(t_ho, 1),
                               expected=exp, observed=obs_ho, voltages=vs))

        # Measure exact earliest time dot_q becomes continuously valid (within 10%/90% rails) before t_cap.
        win_start = t_rise[cap_edge - 1] + clk_ins_ps
        mask = (t_arr >= win_start) & (t_arr <= t_cap)
        ts = t_arr[mask]
        valid = np.ones(len(ts), dtype=bool)
        for bit, node in enumerate(out_dot_nodes):
            v = np.asarray(volts[node])[mask]
            valid &= (v >= 0.90 * vdd) if ((exp >> bit) & 1) else (v <= 0.10 * vdd)
        bad_idx = np.where(~valid)[0]
        t_settle = float(ts[bad_idx[-1]]) if len(bad_idx) else win_start
        slack = t_cap - t_settle
        if slack < min_setup_slack_ps:
            min_setup_slack_ps = slack

    # Check local E0 / E1 / g1_0 / g1_1 pulse integrity and zero glitches!
    e0_v = volts[dot_nodes["reg_e0_drv0:Y"]]
    e1_v = volts[dot_nodes["reg_e1_drv:Y"]]
    g1_0_v = volts[dot_nodes["reg_g1_drv_0_lo:Y"]]
    g1_1_v = volts[dot_nodes["reg_g1_drv_1_lo:Y"]]
    e0_peak = round(float(max(e0_v)), 4)
    e1_peak = round(float(max(e1_v)), 4)
    g1_peaks = [round(float(max(g1_0_v)), 4), round(float(max(g1_1_v)), 4)]
    e0_ed = find_edges(time, e0_v, 0.5 * vdd)
    e1_ed = find_edges(time, e1_v, 0.5 * vdd)
    g1_edges = [find_edges(time, v, 0.5 * vdd)["rise_ps"] for v in (g1_0_v, g1_1_v)]
    g1_counts = [len(edges) for edges in g1_edges]
    g1_slots = [slot for _, slot in sorted((t, slot) for slot, edges in enumerate(g1_edges) for t in edges)]
    e0_widths = [round(f - r, 1) for r, f in zip(e0_ed["rise_ps"], e0_ed["fall_ps"])]
    e1_widths = [round(f - r, 1) for r, f in zip(e1_ed["rise_ps"], e1_ed["fall_ps"])]

    if min(e0_peak, e1_peak, *g1_peaks) < 0.90 * vdd:
        errors.append(dict(kind="weak_pulse", e0_peak=e0_peak, e1_peak=e1_peak, g1_peaks=g1_peaks))
    if sum(g1_counts) != len(e1_ed["rise_ps"]):
        errors.append(dict(kind="g1_glitch", g1_counts=g1_counts, e1_count=len(e1_ed["rise_ps"])))
    if front and (len(g1_slots) < front + len(ACTS) or any(slot != i % 2 for i, slot in enumerate(g1_slots))):
        errors.append(dict(kind="slot_sequence", slots=g1_slots))

    # The local front taps also run during reset. Check every complete
    # pulse, allowing the final one to extend beyond the transient.
    front_stats = {}
    for pin, node in front_nodes.items():
        edges = find_edges(time, volts[node], 0.5 * vdd)
        rises, falls = edges["rise_ps"], edges["fall_ps"]
        widths = [fall - rise for rise, fall in zip(rises, falls)]
        peak = min(edges["peak_v"], default=0)
        front_stats[pin] = dict(count=len(widths), min_peak_v=peak,
                                min_width_ps=round(min(widths, default=0), 1))
        if (len(widths) < n_rst + len(ACTS) or peak < 0.9 * vdd or
                any(w <= 0 for w in widths) or
                any(abs((b - a) - t) > 0.25 * t
                    for a, b, t in zip(rises, rises[1:], cyc_periods))):
            errors.append(dict(kind="compressor_pulse", pin=pin, **front_stats[pin]))

    # Measure exact per-component energy over steady-state active cycles (launches 3 .. len-1).
    occ_edges = t_rise[n_rst + 3 : n_rst + len(ACTS) + 1]
    e_dot = sr_check.energy(time, volts["i(vdd_dot)"], vdd, occ_edges)["root_intervals_pj"]
    e_gen = sr_check.energy(time, volts["i(vdd_gen)"], vdd, occ_edges)["root_intervals_pj"]
    e_cts = sr_check.energy(time, volts["i(vdd_cts)"], vdd, occ_edges)["root_intervals_pj"]
    dot_pj = sum(e_dot) / len(e_dot)
    gen_pj = sum(e_gen) / len(e_gen)
    cts_pj = sum(e_cts) / len(e_cts)
    amort4_pj = dot_pj + (gen_pj + cts_pj) / 4.0
    amort8_pj = dot_pj + (gen_pj + cts_pj) / 8.0

    result = dict(
        verdict="pass" if not errors else "fail",
        n_corner=n_corner, p_corner=p_corner, vdd=vdd, temp_c=temp_c,
        rc_scale=rc_scale, ocv_dvth_v=ocv_dvth,
        periods_ps=cyc_periods[:len(ACTS) + n_rst],
        clk_ins_ps=round(clk_ins_ps, 1),
        capture_cycles=front + 3,
        expected_dots=expected_dots,
        observed_setup=observed_setup,
        observed_hold=observed_hold,
        min_csa_setup_slack_ps=round(min_setup_slack_ps, 1),
        w_out=dict(expected=w_out_expected, observed=w_out_obs),
        e0_peak_v=e0_peak, e1_peak_v=e1_peak, g1_peaks_v=g1_peaks,
        e0_min_width_ps=min(e0_widths) if e0_widths else None,
        e1_min_width_ps=min(e1_widths) if e1_widths else None,
        g1_pulse_counts=g1_counts,
        g1_slots=g1_slots,
        dot_pj_per_dot=round(dot_pj, 4),
        gen_pj_total=round(gen_pj, 4),
        cts_pj_total=round(cts_pj, 4),
        amort4_pj_per_dot=round(amort4_pj, 4),
        amort4_pj_per_mac=round(amort4_pj / 4.0, 4),
        amort8_pj_per_dot=round(amort8_pj, 4),
        amort8_pj_per_mac=round(amort8_pj / 4.0, 4),
        wire_stats=dict(top=top_stats, gen=gen_stats, dot=dot_stats),
        errors=errors,
        samples_sha256=payload_sha256(out_dir / "trace.raw"),
    )
    if front_stats:
        result["compressor_pulses"] = front_stats
    (out_dir / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    p_str = f"{periods_ps}ps" if isinstance(periods_ps, (int, float)) else "var"
    print(
        f"[{result['verdict'].upper():4s}] {n_corner}/{p_corner} {vdd:.2f}V {temp_c:4d}C rc={rc_scale:g} "
        f"ocv={ocv_dvth:+.3f}V T={p_str:8s} | su/ho={sum(a==b for a,b in zip(expected_dots, observed_setup))}/"
        f"{sum(a==b for a,b in zip(expected_dots, observed_hold))} | CSA_slk={min_setup_slack_ps:6.0f}ps | "
        f"E0/E1={e0_peak:.2f}/{e1_peak:.2f}V | {amort4_pj:.3f} pJ/dot ({amort4_pj/4:.3f} pJ/MAC)"
        + (f" | ERR={errors[:2]}" if errors else ""),
        flush=True,
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--n-corner", default="tt", choices=("tt", "ff", "ss"))
    parser.add_argument("--p-corner", default="tt", choices=("tt", "ff", "ss"))
    parser.add_argument("--vdd", type=float, default=1.80)
    parser.add_argument("--temp", type=int, default=25)
    parser.add_argument("--period-ps", type=float, nargs="+", default=[2400.0])
    parser.add_argument("--rc", type=float, default=1.0)
    parser.add_argument("--ocv-dvth", type=float, default=0.0)
    args = parser.parse_args()
    per = args.period_ps[0] if len(args.period_ps) == 1 else args.period_ps
    res = run_case(
        args.root, args.out,
        n_corner=args.n_corner, p_corner=args.p_corner,
        vdd=args.vdd, temp_c=args.temp, periods_ps=per,
        rc_scale=args.rc, ocv_dvth=args.ocv_dvth,
    )
    if res["verdict"] != "pass":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
