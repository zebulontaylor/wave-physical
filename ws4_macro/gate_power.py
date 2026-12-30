"""Prepare hierarchical SDF gate benches and compute matched-activity power for macro WS arrays."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from gate import models, trial
from int8 import power as int8_power, pulses as int8_pulses
from power import activity, recount
from screen import check_annotation, digest, dump, run
from surfing.single_rail import map as mapper

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LENGTH = 16
MATRICES = 628
CYCLES = (MATRICES - 2) * LENGTH
SEED = 0x5EED_4444
VDD = 1.8
FILES = ("cells.v", "routed.v", "power_tb.sv", "vectors.hex", "power.sdf")


def vectors(size):
    """Generate size stationary weight rows + 628 back-to-back L=16 activation matrices."""
    state = SEED

    def nxt16():
        nonlocal state
        state ^= (state << 13) & 0xFFFFFFFF
        state ^= state >> 17
        state ^= (state << 5) & 0xFFFFFFFF
        return state & 0xFFFF

    bus_w = 4 * size
    hex_w = (bus_w + 16 * size) // 4
    w_in_seq = [0xF5A3, 0x3CF9, 0x96E5, 0xC35F] if size == 4 else [
        (nxt16() << 16) | nxt16() for _ in range(8)
    ]
    w_row = list(reversed(w_in_seq))
    lines = [f"{w:0{hex_w}x}" for w in w_in_seq]

    for m in range(MATRICES):
        sums = [0] * size
        for i in range(LENGTH):
            val = nxt16() if size == 4 else ((nxt16() << 16) | nxt16())
            act = ((1 << bus_w) - 1) if i == m % LENGTH else val
            for c in range(size):
                dot = sum(((act >> (4 * r)) & 0xF) * ((w_row[r] >> (4 * c)) & 0xF) for r in range(size))
                sums[c] = (sums[c] + dot) & 0xFFFF
            packed = act
            for c in range(size):
                packed |= sums[c] << (bus_w + 16 * c)
            lines.append(f"{packed:0{hex_w}x}")
    return lines


def expected_results(lines, size, latency):
    bus_w = 4 * size
    out = []
    for m in range(MATRICES):
        row = int(lines[size + m * LENGTH + LENGTH - 1], 16)
        base = m * LENGTH + LENGTH - 1 + latency
        for c in range(size):
            val = (row >> (bus_w + 16 * c)) & 0xFFFF
            out.append(f"{base + c} {c} {val:04x}")
    return out


def strip_macro_power_ports(verilog_text):
    """Strip VDD/VSS power ports from OpenROAD routed ws4_dot_macro Verilog for signal-only sim."""
    text = re.sub(r",\s*VSS,\s*VDD\);", ");", verilog_text)
    text = re.sub(r"^\s*inout\s+(VDD|VSS);\s*\n", "", text, flags=re.M)
    return text


def clean_sdf(raw, cells, drop_celltype=None):
    """Strip TIMINGCHECK, output-port INTERCONNECT, dummy negative arcs, and blackbox cells."""
    sdf = raw
    if drop_celltype:
        marker = f'(CELL\n  (CELLTYPE "{drop_celltype}")'
        out, i = [], 0
        while True:
            pos = sdf.find(marker, i)
            if pos == -1:
                out.append(sdf[i:])
                break
            out.append(sdf[i:pos])
            depth, j = 0, pos
            while j < len(sdf):
                if sdf[j] == "(":
                    depth += 1
                elif sdf[j] == ")":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            while j < len(sdf) and sdf[j] in " \t\r\n":
                j += 1
            i = j
        sdf = "".join(out)
    # Remove INTERCONNECT to top-level output ports (VCS applies them onto cell paths).
    sdf = re.sub(r"    \(INTERCONNECT \S+/Q [^ /]+ .*\n", "", sdf)
    sdf = re.sub(r"  \(TIMINGCHECK\n.*?\n  \)\n", "", sdf, flags=re.S)
    sdf = sdf.replace("(IOPATH CLK Q ", "(IOPATH (posedge CLK) Q ")
    # Drop negative dummy clkload output arcs (unloaded CTS dummy cells).
    def drop_neg_dummy(m):
        block = m.group(0)
        if re.search(r"\(INSTANCE clkload\d+\)", block) and re.search(r"\(IOPATH .*[(:]-", block):
            return ""
        return block
    sdf = re.sub(r" \(CELL\n.*?\n \)\n", drop_neg_dummy, sdf, flags=re.S)
    found = set(re.findall(r"\(INSTANCE (\w+)\)", sdf))
    missing = {inst for inst, (kind, pins) in cells.items()
               if not (re.fullmatch(r"clkload\d+", inst) and set(pins) == {"A"})
               and kind not in (mapper.RELAY, "sky130_fd_sc_hd__diode_2")
               and inst not in found}
    if missing:
        raise ValueError(f"SDF missing {len(missing)} cells: {sorted(missing)[:8]}")
    if "(TIMINGCHECK" in sdf:
        raise ValueError("remaining TIMINGCHECK in SDF")
    return sdf, dict(cells=len(found), interconnects=sdf.count("(INTERCONNECT "))


def merge_hierarchical_sdf(top_sdf, macro_sdf, macro_insts):
    """Merge cleaned top-level SDF with prefixed per-macro SDFs."""
    top_clean = top_sdf.rstrip()
    if not top_clean.endswith(")"):
        raise ValueError("unexpected top SDF ending")
    first_cell = macro_sdf.find(" (CELL")
    if first_cell == -1:
        first_cell = macro_sdf.find("(CELL")
    if first_cell == -1:
        raise ValueError("no CELL blocks in macro SDF")
    macro_body = macro_sdf[first_cell:].rstrip()
    if not macro_body.endswith(")"):
        raise ValueError("unexpected macro SDF ending")
    macro_body = macro_body[:-1].rstrip()
    parts = [top_clean[:-1].rstrip()]
    for inst in sorted(macro_insts):
        prefixed = re.sub(
            r"\(INSTANCE(?: ([^)\s]+))?\)",
            lambda m, p=inst: f"(INSTANCE {p}/{m[1]})" if m[1] else f"(INSTANCE {p})",
            macro_body,
        )
        parts.append(prefixed)
    return "\n".join(parts) + "\n)\n"


def sta_sdf(out, top_name, lib, extra_lib, netlist, spef, period):
    tcl = f"""read_liberty "{lib}"
read_liberty "{extra_lib}"
read_verilog "{netlist}"
link_design {top_name}
set_cmd_units -time ns -capacitance pf
read_spef "{spef}"
report_parasitic_annotation -report_unannotated > parasitics.rpt
create_clock -name clk -period [expr {{0.001 * {period}}}] [get_ports clk]
set_propagated_clock [get_clocks clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.1 [get_ports clk]
set_input_transition 0.024 [get_ports {{fast* eval*}}]
set_load 0.006 [all_outputs]
write_sdf -no_timestamp -include_typ -digits 6 raw.sdf
"""
    (out / "sdf.tcl").write_text(tcl)
    run(["sta", "-no_init", "-exit", "sdf.tcl"], out, "sta.log")
    log = (out / "sta.log").read_text()
    if "Warning:" in log:
        raise ValueError(f"inspect {out / 'sta.log'}")
    return log.splitlines()[0]


def prepare(name, array_dir, macro_dir, lib, period, plan):
    meta = json.loads((array_dir / "meta.json").read_text())
    size = meta["size"]
    top_name = meta["top"]
    latency = meta["latency"]
    bus_w = 4 * size
    n_macros = meta["macro_count"]

    out = ROOT / "build/gate" / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    # Shift macro pulse roots by top-level macro clock arrival so pulses stay aligned at each macro pin!
    timing = json.loads((array_dir / "timing.json").read_text())
    clk_shift = round((timing["macro_skew"]["macro_clk_early_ps"] + timing["macro_skew"]["macro_clk_late_ps"]) / 2)
    base_roots = int8_power.pulse_roots(plan)
    roots = {k: (start + clk_shift, width) for k, (start, width) in base_roots.items()}

    top_verilog = (array_dir / "routed.v").read_text()
    top_cells = int8_power.inventory(array_dir / "routed.v")
    macro_cells = int8_power.inventory(macro_dir / "routed.v")
    macro_insts = sorted(re.findall(r"^\s*ws4_dot_macro\s+(\w+)\s*\(", top_verilog, re.M))
    if len(macro_insts) != n_macros:
        raise ValueError(f"expected {n_macros} ws4_dot_macro instances in routed.v, found {len(macro_insts)}")
    shell_cells = top_cells

    all_kinds = ({k for k, _ in shell_cells.values()} | {k for k, _ in macro_cells.values()}) - {mapper.RELAY}
    tagged, model = models.generate(lib, all_kinds)
    model += int8_power.RELAY

    with TemporaryDirectory(dir=out) as temp:
        tdir = Path(temp)
        tagged_lib = tdir / lib.name
        tagged_lib.write_text(tagged)
        # 1) Top-level SDF (shell cells + interconnect).
        top_work = tdir / "top"
        top_work.mkdir()
        version = sta_sdf(top_work, top_name, tagged_lib, macro_dir / "ws4_dot_macro.lib",
                          array_dir / "routed.v", array_dir / "routed.spef", period)
        top_raw = (top_work / "raw.sdf").read_text()
        top_sdf, top_cov = clean_sdf(top_raw, shell_cells, drop_celltype="ws4_dot_macro")

        # 2) Macro-level SDF (internal 420 cells + P30 relays + internal wires).
        mac_work = tdir / "macro"
        mac_work.mkdir()
        proxy_lib = mac_work / "proxy.lib"
        proxy_lib.write_text(int8_pulses._proxy())
        sta_sdf(mac_work, "ws4_dot_macro", tagged_lib, proxy_lib,
                macro_dir / "routed.v", macro_dir / "routed.spef", period)
        mac_raw = (mac_work / "raw.sdf").read_text()
        mac_sdf, mac_cov = clean_sdf(mac_raw, macro_cells)
        mac_sdf = int8_power.relay_delays(mac_sdf, plan)

    merged_sdf = merge_hierarchical_sdf(top_sdf, mac_sdf, macro_insts)
    (out / "power.sdf").write_text(merged_sdf)
    (out / "cells.v").write_text(model)
    combined_v = (array_dir / "routed.v").read_text() + "\n" + strip_macro_power_ports((macro_dir / "routed.v").read_text())
    (out / "routed.v").write_text(combined_v)
    (out / "vectors.hex").write_text("\n".join(vectors(size)) + "\n")

    # Build activity probe list: shell pins + top ports + macro internal pins (m_r0_c0..).
    shell_pins = activity.pins(shell_cells, {"launches": []})
    shell_pins.extend(("rst", "w_load", "in_valid", "in_first", "in_last"))
    for port in ("a", "w_in"):
        shell_pins.extend(f"{port}[{i}]" for i in range(bus_w))
    for port in roots:
        shell_pins.extend(f"{port}[{i}]" for i in range(n_macros))
    macro_pins_local = activity.pins(macro_cells, {"launches": []})
    all_probes = list(shell_pins)
    for inst in macro_insts:
        all_probes.extend(f"{inst}/{p}" for p in macro_pins_local)

    pulses_sv = []
    for port, (start, width) in roots.items():
        pulses_sv.append(f"""    logic [NMacros-1:0] {port} = 0;
    initial begin
        #(period_ps + {start});
        forever begin
            {port} = '1;
            #{width};
            {port} = '0;
            #(period_ps - {width});
        end
    end""")

    probes_sv = "\n".join(f"    assign probes[{i}] = dut.{pin.replace('/', '.')};"
                          for i, pin in enumerate(all_probes))
    report_sv = "\n".join(f'        emit_pin({i}, "{pin}");' for i, pin in enumerate(all_probes))
    block = Path(activity.__file__).with_name("activity.sv.in").read_text()
    block = re.sub(r"        // Start after.*?repeat \(3\) @\(posedge capture_clk\[0\]\);\n",
                   "", block, flags=re.S)
    block = block.replace("Words - 4", "Words - 2 * Length")
    block = block.replace("int toggles", "int rises [0:PinCount-1];\n    int toggles")
    block = block.replace("toggles[k]++;", "toggles[k]++;\n                if (probes[k]) rises[k]++;")
    block = block.replace("toggles[k] = 0;", "toggles[k] = 0;\n            rises[k] = 0;")
    block = block.replace('"%s %0d %0d", name, toggles[k], high_fs[k]',
                          '"%s %0d %0d %0d", name, toggles[k], high_fs[k], rises[k]')
    block = block.replace("@COUNT@", str(len(all_probes))).replace("@TAPS@", probes_sv)
    block = block.replace("@REPORT@", report_sv)

    col_w = 2 if size == 4 else 3
    vec_w = bus_w + 16 * size
    values = dict(
        PERIOD=period, LENGTH=LENGTH, MATRICES=MATRICES, TRIAL=name,
        LATENCY=latency, WINDOW_EDGE=LENGTH - 1 + latency,
        WEIGHT_ROWS=size, NCOLS=size, COLW=col_w, BUSW=bus_w,
        NMACROS=n_macros, VECW=vec_w, TOP=top_name,
        PULSES="\n".join(pulses_sv), ACTIVITY=block,
    )
    tb = re.sub(r"@(\w+)@", lambda m: str(values[m[1]]), (HERE / "macro_power_tb.sv.in").read_text())
    (out / "power_tb.sv").write_text(tb)
    info = dict(top=top_name, size=size, period_ps=period, latency=latency,
                dot_cycles=meta["dot_cycles"], clk_shift_ps=clk_shift,
                opensta=version, top_annotation=top_cov, macro_annotation=mac_cov,
                macro_insts=macro_insts, roots=roots,
                sha256={k: digest(out / k) for k in FILES})
    dump(out / "manifest.json", info)
    print(f"Prepared {out} ({len(all_probes)} activity probes, clk_shift={clk_shift} ps) -> "
          f"../wave-lab/scripts/cae.sh wave-int8-gate {name}")
    return out


def sta_power(out, top_name, lib, extra_lib, netlist, spef, period, act_lines):
    out.mkdir(parents=True, exist_ok=True)
    (out / "activity.tcl").write_text("\n".join(act_lines) + "\n")
    tcl = f"""read_liberty "{lib}"
read_liberty "{extra_lib}"
read_verilog "{netlist}"
link_design {top_name}
set_cmd_units -time ns -capacitance pf
read_spef "{spef}"
report_parasitic_annotation -report_unannotated > parasitics.rpt
create_clock -name clk -period [expr {{0.001 * {period}}}] [get_ports clk]
set_propagated_clock [get_clocks clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.1 [get_ports clk]
set_input_transition 0.024 [get_ports {{fast* eval*}}]
set_load 0.006 [all_outputs]
source activity.tcl
report_activity_annotation -report_unannotated -report_annotated > coverage.rpt
report_power -digits 8 > power.rpt
report_power -instances [get_cells *] -digits 8 > instances.rpt
set fp [open caps.tsv w]
foreach pin [get_pins -of_objects [get_cells *] -filter "direction == output"] {{
    foreach net [get_nets -quiet -of_objects $pin] {{
        if {{$net eq "NULL"}} {{continue}}
        puts $fp "[get_property $pin full_name]\\t[$net capacitance [sta::cmd_corner] max]"
    }}
}}
close $fp
"""
    (out / "pwr.tcl").write_text(tcl)
    run(["sta", "-no_init", "-exit", "pwr.tcl"], out, "sta.log")
    if "Warning:" in (out / "sta.log").read_text():
        raise ValueError(f"inspect {out / 'sta.log'}")


def analyze(logs, out, array_dir, macro_dir, lib, period, plan):
    meta = json.loads((array_dir / "meta.json").read_text())
    timing = json.loads((array_dir / "timing.json").read_text())
    size = meta["size"]
    latency = meta["latency"]
    summary = (logs / "summary.log").read_text().splitlines()
    if (f"PASS power_tb period_ps={period} checked={MATRICES}" not in summary or
            "Regression exit code 0" not in summary or
            summary[-1] != "Log transfer exit code 0, validation exit code 0"):
        raise ValueError(f"{logs}: incomplete CAE regression")
    lines = vectors(size)
    if (logs / "results.log").read_text().lower().splitlines() != expected_results(lines, size, latency):
        raise ValueError(f"{logs}: incorrect matrix results")

    header, *act_rows = (logs / "power.log").read_text().splitlines()
    duration = CYCLES * period * 1000
    measured, rises = {}, {}
    for line in act_rows:
        name, count, high, rising = line.split()
        count, high, rising = int(count), int(high), int(rising)
        if name in measured or count < 0 or not 0 <= high <= duration:
            raise ValueError(f"invalid activity at {name}")
        measured[name] = (count, high / duration)
        rises[name] = rising

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    # 1) Shell power (top-level std cells + clock tree, excluding macro internal power).
    shell_act = []
    for name, (count, duty) in measured.items():
        if name == "clk" or name.startswith("m_r"):
            continue
        flag = "-pins" if "/" in name else "-input_ports"
        shell_act.append(f"set_power_activity {flag} {{{name}}} -activity {count / CYCLES} -duty {duty}")
    # Also annotate macro output pins dot_q/w_out at top level so top-level switching caps are exact.
    top_verilog = (array_dir / "routed.v").read_text()
    top_cells = int8_power.inventory(array_dir / "routed.v")
    macro_insts = sorted(re.findall(r"^\s*ws4_dot_macro\s+(\w+)\s*\(", top_verilog, re.M))
    if len(macro_insts) != meta["macro_count"]:
        raise ValueError(f"expected {meta['macro_count']} macro instances, found {len(macro_insts)}")
    for inst in macro_insts:
        for b in range(10):
            src = f"{inst}/dq_{b}/Q"
            c, d = measured[src]
            shell_act.append(f"set_power_activity -pins {{{inst}/dot_q[{b}]}} -activity {c / CYCLES} -duty {d}")
        for b in range(4):
            src = f"{inst}/wq_{12 + b}/Q"
            c, d = measured[src]
            shell_act.append(f"set_power_activity -pins {{{inst}/w_out[{b}]}} -activity {c / CYCLES} -duty {d}")
    sta_power(out / "shell", meta["top"], lib, macro_dir / "ws4_dot_macro.lib",
              array_dir / "routed.v", array_dir / "routed.spef", period, shell_act)

    # Read shell instance power (sum all non-macro instances).
    shell_total_w = 0.0
    shell_seq_w = shell_clk_w = shell_comb_w = 0.0
    for line in (out / "shell/instances.rpt").read_text().splitlines():
        parts = line.split()
        if len(parts) == 5 and parts[4] not in ("Instance", "Total") and not parts[4].startswith("m_r"):
            try:
                tot = float(parts[3])
            except ValueError:
                continue
            shell_total_w += tot
            inst = parts[4]
            kind = top_cells.get(inst, ("",))[0]
            if inst.startswith("clk"):
                shell_clk_w += tot
            elif "dfxtp_" in kind:
                shell_seq_w += tot
            else:
                shell_comb_w += tot
    shell_pj = shell_total_w * period  # W * ps = pJ!

    # 2) Per-macro Liberty + relay energy across all macro instances!
    proxy_text = int8_pulses._proxy().replace("library(pulse) {", f"""library(pulse) {{
    operating_conditions(tt) {{ voltage : {VDD}; temperature : 25; process : 1; }}
    default_operating_conditions : "tt";""")
    macro_cells = int8_power.inventory(macro_dir / "routed.v")
    macro_lib_pj = macro_intr_pj = macro_bias_pj = 0.0
    macro_seq_pj = macro_clk_pj = macro_comb_pj = 0.0
    for inst in macro_insts:
        mdir = out / inst
        mdir.mkdir(parents=True)
        (mdir / "proxy.lib").write_text(proxy_text)
        m_meas, m_rises, m_act = {}, {}, []
        prefix = inst + "/"
        for k, v in measured.items():
            if k.startswith(prefix):
                local = k[len(prefix):]
                m_meas[local] = v
                m_rises[local] = rises[k]
                if local == "clk":
                    continue
                m_act.append(f"set_power_activity -pins {{{local}}} -activity {v[0] / CYCLES} -duty {v[1]}")
        # Add macro input port activities from top-level ports/wires.
        for b in range(16):
            port = f"a[{b}]" if inst.startswith("m_r0_") else f"a[{16 + b}]"
            c, d = measured[port]
            m_act.append(f"set_power_activity -input_ports {{a[{b}]}} -activity {c / CYCLES} -duty {d}")
        for port in ("w_load",):
            c, d = measured[port]
            m_act.append(f"set_power_activity -input_ports {{{port}}} -activity {c / CYCLES} -duty {d}")
        col = int(inst.split("_c")[1])
        row = int(inst.split("_r")[1].split("_")[0])
        midx = row * size + col
        for b in range(4):
            src_c, src_d = (0, 0.0) if row == 1 else measured[f"w_in[{4*col + b}]"]
            m_act.append(f"set_power_activity -input_ports {{w_in[{b}]}} -activity {src_c / CYCLES} -duty {src_d}")
        for port in ("fast0", "eval0", "fast1", "eval1"):
            c, d = measured[f"{port}[{midx}]"]
            m_act.append(f"set_power_activity -input_ports {{{port}}} -activity {c / CYCLES} -duty {d}")
        sta_power(mdir, "ws4_dot_macro", lib, mdir / "proxy.lib",
                  macro_dir / "routed.v", macro_dir / "routed.spef", period, m_act)
        # Sum macro power cleanly via recount + relay_energy.
        m_pwr = recount.power_summary(mdir, m_meas, CYCLES, period, VDD)
        m_rel = int8_power.relay_energy(mdir, plan, m_meas, m_rises)
        macro_lib_pj += m_pwr["pj_per_result"]
        macro_seq_pj += m_pwr["sequential_w"] * period
        macro_clk_pj += m_pwr["clock_w"] * period
        macro_comb_pj += m_pwr["combinational_w"] * period
        macro_intr_pj += m_rel["relay_intrinsic_pj"]
        macro_bias_pj += m_rel["relay_bias_pj"]

    total_pj = shell_pj + macro_lib_pj + macro_intr_pj + macro_bias_pj
    macs = meta["macs_per_cycle"]
    gmac_s = macs / (period / 1000.0)
    cell_um2 = timing["area"]["total_cell_um2"]
    result = dict(
        top=meta["top"], size=size, period_ps=period, latency=latency,
        dot_cycles=meta["dot_cycles"], macs_per_cycle=macs,
        cell_um2=cell_um2, core_um2=timing["area"]["core_um2"],
        gmac_s=gmac_s, gmac_s_mm2_cell=gmac_s / (cell_um2 / 1e6),
        gmac_s_mm2_core=gmac_s / (timing["area"]["core_um2"] / 1e6),
        mw=total_pj / (period / 1000.0),
        pj_per_cycle=total_pj, pj_per_mac=total_pj / macs,
        breakdown_pj=dict(
            shell_total=round(shell_pj, 4),
            shell_seq=round(shell_seq_w * period, 4),
            shell_clk=round(shell_clk_w * period, 4),
            shell_comb=round(shell_comb_w * period, 4),
            macro_liberty=round(macro_lib_pj, 4),
            macro_seq=round(macro_seq_pj, 4),
            macro_clk=round(macro_clk_pj, 4),
            macro_comb=round(macro_comb_pj, 4),
            relay_intrinsic=round(macro_intr_pj, 4),
            relay_bias=round(macro_bias_pj, 4),
        ),
        logs=str(logs),
    )
    dump(out / "energy.json", result)
    print(f"{meta['top']} @ {period} ps: {gmac_s:.2f} GMAC/s, {result['gmac_s_mm2_cell']:.1f} GMAC/s/mm^2(cell), "
          f"{result['mw']:.2f} mW, {result['pj_per_mac']:.3f} pJ/MAC (total={total_pj:.2f} pJ/cyc)")
    print("  breakdown_pj:", result["breakdown_pj"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for cname in ("prepare", "analyze"):
        p = sub.add_parser(cname)
        if cname == "prepare":
            p.add_argument("name")
        else:
            p.add_argument("logs", type=Path)
            p.add_argument("out", type=Path)
        p.add_argument("array", type=Path)
        p.add_argument("macro", type=Path)
        p.add_argument("--period-ps", type=int, required=True)
    args = parser.parse_args()
    lib = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
    plan = json.loads((args.macro.resolve() / "pulses.json").read_text())
    if args.cmd == "prepare":
        prepare(args.name, args.array.resolve(), args.macro.resolve(), lib, args.period_ps, plan)
    else:
        analyze(args.logs.resolve(), args.out.resolve(), args.array.resolve(), args.macro.resolve(),
                lib, args.period_ps, plan)


if __name__ == "__main__":
    main()
