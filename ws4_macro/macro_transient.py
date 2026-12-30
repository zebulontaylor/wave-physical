"""Transistor-level ngspice verification of the routed ws4_dot_macro hard macro.

Extracts all 298 P30 cells + coupled RC wiring from ws4_dot_macro/routed.spef
with real internal dq_*/D receiver loads and real aq_*/Q launch timing.
Supports both DOT_CYCLES=2 (2*T) and DOT_CYCLES=3 (3*T) capture alignment,
plus extended directed & random stress bursts.
"""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import shutil
from statistics import median
import tarfile
from tempfile import TemporaryDirectory

from int8 import transient as int8_tr
from surfing.extracted import network
from surfing.single_rail import (
    check as sr_check, generic_vectors, map as mapper, pulse_check, spice,
)
from surfing.single_rail.route import OPENROAD
from surfing.tile.trace import payload_sha256, read_raw
from surfing.wires.report import digest, extract
from ws4.build import P30_ARCHIVE, p30_design_two_bank
from ws4.transient import WORDS

PREFIX = "p30_"

# Additional 12-word stress burst (all-zero, all-max, carry flips, pseudorandom).
STRESS_WORDS = [
    0x0000_0000,  # 0
    0xFFFF_FFFF,  # 900
    0x16FF_1AFF,  # 511
    0x26FF_1AFF,  # 512 (all 10 sum bits flip)
    0x16FF_1AFF,  # 511 (reverse 10-bit flip)
    0xFFFF_FFFF,  # 900 (repeat max)
    0xFFFF_FFFF,  # 900
    0x0000_0000,  # 0
    0x7E3B_D4A9,
    0xC81F_92E6,
    0x4B92_6D7C,
    0xF0F0_0F0F,
]


def terminals(folder, design):
    top = json.loads((folder / "mapped.json").read_text())["modules"]["ws4_dot_macro"]
    cells = {name: (kind.removeprefix(mapper.PREFIX), float(area))
             for name, kind, area in map(str.split, (folder / "cells.tsv").read_text().splitlines())}
    expected = {PREFIX + c["name"]: c["type"] for c in design["cells"]}
    found = {n: k for n, (k, _) in cells.items() if n.startswith(PREFIX)}
    if expected != found:
        raise ValueError(f"routed macro P30 differs from proved design: {set(expected) ^ set(found)}")
    nets = defaultdict(dict)
    aliases = {}
    bits = {}
    for cell in design["cells"]:
        name = cell["name"]
        for pin, net in cell["pins"].items():
            bit, = top["cells"][PREFIX + name]["connections"][pin]
            if bits.setdefault(bit, net) != net:
                raise ValueError(f"shorted net at {name}:{pin}")
            key = f"{name}:{pin}"
            nets[net][PREFIX + key] = "output" if pin == mapper.output_pin(cell["type"]) else "input"
            aliases[key] = PREFIX + key

    receivers = {}
    launch_qs = {}
    out_set = set(design["outputs"])
    in_set = set(design["inputs"])
    for name, cell in top["cells"].items():
        if name.startswith(PREFIX):
            continue
        for pin, (bit,) in cell["connections"].items():
            if bit not in bits:
                continue
            net = bits[bit]
            if pin == "Q" and net in in_set:
                aliases[net] = f"{name}:{pin}"
                nets[net][aliases[net]] = "output"
                launch_qs[net] = f"{name}/{pin}"
            elif pin == "D" and net in out_set and cells[name][0].startswith("dfxtp_"):
                aliases[net] = f"{name}:{pin}"
                nets[net][aliases[net]] = "input"
                receivers[net] = cells[name][0]
    for port in design["phases"] + design["evaluates"]:
        aliases[port] = port.replace("phase", "fast")
        nets[port][aliases[port]] = "output"
    if len(launch_qs) != 32 or len(receivers) != 10:
        raise ValueError(f"expected 32 launches and 10 captures, got {len(launch_qs)}, {len(receivers)}")
    return nets, aliases, sum(cells[n][1] for n in expected), receivers, launch_qs


def _wiring_macro(spef, expected, aliases):
    import re
    head, *sections = re.sub(r"\[(\d+)\]", r"_\1", spef).split("\n*D_NET ")
    names = dict(re.findall(r"^(\*\d+) (\w+)$", head, re.M))
    by_pin = {pin: net for net, pins in expected.items() for pin in pins}
    selected, nets, nodes, net_names = [], {}, set(), {}
    for section in sections:
        conn, rest = section.split("\n*CAP\n")
        inst_pins = [f"{names[t]}:{p}" for t, p in re.findall(r"^\*I (\*\d+):(\w+) ", conn, re.M)]
        port_pins = [names.get(t, t) for t in re.findall(r"^\*P (\S+) ", conn, re.M)]
        local = {by_pin[pin] for pin in inst_pins + port_pins if pin in by_pin}
        if not local:
            continue
        key, = local
        net = names[conn.split()[0]]
        net_names[key] = net
        net_pins = dict(expected[key])
        for pin in inst_pins + port_pins:
            if pin not in net_pins:
                net_pins[pin] = "input"
        nets[net] = net_pins
        caps, res = rest.split("\n*RES\n")
        nodes.update(node for line in res.splitlines() for node in line.split()[1:3])
        selected.append((conn, caps, res))
    if len(nets) != len(expected):
        missing = set(expected) - set(net_names)
        raise ValueError(f"missing extracted nets: {sorted(missing)[:8]}")
    reduced = [head]
    grounded = 0.0
    for conn, caps, res in selected:
        rows = []
        for line in caps.splitlines():
            fields = line.split()
            if len(fields) == 4:
                number, a, b, value = fields
                if a not in nodes or b not in nodes:
                    own, = {a, b} & nodes
                    line = f"{number} {own} {value}"
                    grounded += 1000 * float(value)
            rows.append(line)
        reduced.append("\n".join([conn, "*CAP", *rows, "*RES", res]))
    reduced = "\n*D_NET ".join(reduced)
    rc, _ = extract(reduced, nets)
    probes = {key: "pin_" + key.lower().replace(":", "_") if ":" in key else key for key in aliases}
    pins = {pin: probes[key] for key, pin in aliases.items()}
    for net_pins in nets.values():
        for pin in net_pins:
            if pin not in pins:
                pins[pin] = "ext_" + pin.lower().replace(":", "_")
    wires, stats = network.wires(dict(nets=nets), reduced, pins, coupled=True)
    stats.update(nets=len(nets), external_coupling_grounded_ff=round(grounded, 6))
    return (probes, wires, stats), {key: rc[net]["cap_ff"] for key, net in net_names.items()}


def run_transient(folder, out, *, period_ps=None, phases_ps=None, eval_ps=None,
                  widths_ps=None, eval_width_ps=120, dot_cycles=2, read_ps=None,
                  words=None, x_late_ps=None, reset_late_ps=None):
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    design_file = folder / "region_design.json"
    design = json.loads(design_file.read_text()) if design_file.exists() else p30_design_two_bank()
    timing = json.loads((folder / "pulses.json").read_text())
    liberty = Path(os.environ.get("SKY130HD", OPENROAD / "test/sky130hd")) / mapper.TT
    nets, aliases, area, receivers, launch_qs = terminals(folder, design)
    loads = int8_tr.receiver_loads(liberty, receivers)
    route, wire_ff = _wiring_macro((folder / "routed.spef").read_text(), nets, aliases)
    word_list = WORDS if words is None else words

    if period_ps is None:
        schedule = timing["scalar_schedule"]
        read = timing["scalar_read_ps"]
        launch_ps = timing["scalar_launch_ps"]
    else:
        launch_ps = timing["scalar_launch_ps"]
        cap_rows = [r["capture"] for r in timing["stages"][1]["relays"]]
        cap_clk = round(median((c["clock_early_ps"] + c["clock_late_ps"]) / 2 for c in cap_rows))
        read = read_ps if read_ps is not None else (dot_cycles * period_ps + cap_clk - launch_ps)
        schedule = dict(
            period_ps=period_ps, guard_ps=30, eval_width_ps=eval_width_ps,
            phases_ps=phases_ps, eval_ps=eval_ps, widths_ps=widths_ps,
            stages=[dict(min_eval_ps=eval_width_ps - 20, min_leaf_ps=w - 20,
                         x_late_ps=(x_late_ps[idx] if x_late_ps else b["x_late_ps"]),
                         reset_late_ps=(reset_late_ps[idx] if reset_late_ps else b["reset_late_ps"]))
                    for idx, (w, b) in enumerate(zip(widths_ps, timing["stages"]))],
        )

    expected = [sr_check.dot4(w) for w in word_list]
    base_design = p30_design_two_bank()
    bits = generic_vectors.expected(base_design, word_list)
    if generic_vectors.pack(base_design, bits) != expected:
        raise ValueError("relay bit expectations disagree with dot4 arithmetic")

    with TemporaryDirectory() as tmp:
        cand = Path(tmp)
        with tarfile.open(P30_ARCHIVE, "r:xz") as tf:
            tf.extractall(cand)
        hashes = {name: digest(folder / name) for name in
                  ("mapped.json", "routed.v", "routed.spef", "cells.tsv", "pulses.json")}
        hashes["pulse_relay.spice"] = digest(cand / "route/pulse_relay.spice")
        summary = dict(cell_area_um2=round(area, 6), sha256=hashes)
        stage_design = dict(design, outputs=base_design["outputs"])
        probes, wires, stats = route
        stage_probes = dict(probes)
        for base_out in base_design["outputs"]:
            stage_probes.setdefault(base_out, base_out)
        meta = spice.stage(cand, (stage_design, summary, stage_probes, wires, stats), schedule, out, word_list, bits, "tt", 5)

    deck = out / "run.sp"
    text = deck.read_text()
    out_map = dict(zip(base_design["outputs"], design["outputs"]))
    new_outputs = {}
    extra_saves = []
    for i, (base_out, real_out) in enumerate(zip(base_design["outputs"], design["outputs"])):
        label = f"Cout{i} {base_out} 0 "
        if text.count(label + "6f\n") != 1:
            raise ValueError(f"expected one receiver at {base_out}")
        node = probes[real_out]
        text = text.replace(label + "6f\n", f"Cout{i} {node} 0 {loads[real_out]:g}f\n")
        if node != base_out:
            extra_saves.append(f"v({node})")
    if extra_saves:
        text = text.replace(".control\n", ".save " + " ".join(extra_saves) + "\n.control\n")
    for entry in meta["stages"][-1]["pulses"]:
        old = entry["output"]
        if old in out_map:
            node = probes[out_map[old]]
            entry["output"] = node
            new_outputs[node] = entry["values"]
        else:
            new_outputs[old] = entry["values"]
    meta["outputs"] = new_outputs
    deck.write_text(text)
    meta["sha256"]["run.sp"] = digest(deck)
    meta.update(input_ports=design["inputs"], output_ports=design["outputs"],
                output_load_ff=loads, relay_counts=[15, 10], expected_words=expected,
                scalar_launch_ps=launch_ps, dot_cycles=dot_cycles, read_ps=read,
                boundary={key: pin for key, pin in aliases.items() if ":" not in key})
    (out / "meta.json").write_text(json.dumps(meta, indent=2, allow_nan=False) + "\n")

    spice.simulate(out)
    time, volts = read_raw(out / "trace.raw", meta["stop_ps"])
    out_nodes = [probes[o] for o in design["outputs"]]
    has_obuf = out_nodes != base_design["outputs"]

    # Audit all 25 relays (D/E/FAST/X/reset/pulse) strictly on their physical relay pins.
    if has_obuf:
        meta_relay = json.loads(json.dumps(meta))
        for entry in meta_relay["stages"][-1]["pulses"]:
            entry["output"] = entry["x"]
        relay_ports = [entry["x"] for entry in meta_relay["stages"][-1]["pulses"]]
        relay_report = lambda *a: sr_check.report(*a, ports=relay_ports, expected_words=expected)
        result = pulse_check.audit(meta_relay, time, volts, None, report_fn=relay_report)
        # Check exact far-end capture pins (dq_*/D = obuf_*_3) at read_ps.
        launches = meta["launches_ps"]
        supply = meta["supply_v"]
        obs_words = []
        read_lo, read_hi = -1e9, 1e9
        obuf_errors = []
        for i, launch in enumerate(launches):
            val = sr_check.output_word(time, volts, launch + read, supply, out_nodes)
            obs_words.append(val)
            if val != expected[i]:
                obuf_errors.append(dict(kind="output", word=i, expected=expected[i], observed=val))
            for bit, node in enumerate(out_nodes):
                b = (expected[i] >> bit) & 1
                band = sr_check.settled(time, volts[node], b,
                                        launch + read - sr_check.READ_GUARD_PS,
                                        launch + read + sr_check.READ_GUARD_PS, supply)
                if band is None:
                    obuf_errors.append(dict(kind="read", pin=node, word=i, bit=b))
                else:
                    read_lo = max(read_lo, band[0] - launch)
                    read_hi = min(read_hi, band[1] - launch)
        if obuf_errors:
            result["verdict"] = "fail"
            result["errors"]["obuf_read"] = len(obuf_errors)
            result["obuf_diagnostics"] = obuf_errors[:16]
        else:
            result["margin_ps"] = [round(read - read_lo - sr_check.READ_GUARD_PS, 3),
                                   round(read_hi - read - sr_check.READ_GUARD_PS, 3)]
            result["obuf_window_ps"] = [round(read_lo, 3), round(read_hi, 3)]
        result["observed_words"] = obs_words
        result["expected_words"] = expected
        # Recompute occupied energy using actual read_ps.
        draw = sr_check.energy(time, volts["i(vdd)"], supply,
                               launches + [launches[-1] + meta["period_ps"]])
        from math import ceil
        occ_start = ceil(read / meta["period_ps"])
        if 0 <= occ_start < len(launches):
            result["occupied_pj"] = round(
                sum(draw["root_intervals_pj"][occ_start:len(launches)]) / (len(launches) - occ_start), 6
            )
    else:
        report_fn = lambda *a: sr_check.report(*a, ports=out_nodes, expected_words=expected)
        result = pulse_check.audit(meta, time, volts, read, report_fn=report_fn)

    result["samples_sha256"] = payload_sha256(out / "trace.raw")
    (out / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    stage_d = [s["min_d_margin_ps"] for s in result["stages"]]
    print(f"ngspice ws4_dot_macro @ {schedule['period_ps']} ps (DOT_CYCLES={dot_cycles}, read={read} ps, "
          f"words={len(word_list)}): verdict={result['verdict']}, read_margin={result['margin_ps']}, "
          f"stage_d={stage_d}, occupied_pj={result.get('occupied_pj')}, errors={result['errors']}",
          flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macro", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--period-ps", type=int)
    parser.add_argument("--phases-ps", type=int, nargs=2)
    parser.add_argument("--eval-ps", type=int, nargs=2)
    parser.add_argument("--widths-ps", type=int, nargs=2)
    parser.add_argument("--eval-width-ps", type=int, default=120)
    parser.add_argument("--dot-cycles", type=int, default=2)
    parser.add_argument("--read-ps", type=int)
    parser.add_argument("--x-late-ps", type=int, nargs=2)
    parser.add_argument("--reset-late-ps", type=int, nargs=2)
    parser.add_argument("--stress", action="store_true")
    args = parser.parse_args()
    res = run_transient(
        args.macro.resolve(), args.out.resolve(),
        period_ps=args.period_ps, phases_ps=args.phases_ps,
        eval_ps=args.eval_ps, widths_ps=args.widths_ps,
        eval_width_ps=args.eval_width_ps, dot_cycles=args.dot_cycles,
        read_ps=args.read_ps, words=STRESS_WORDS if args.stress else WORDS,
        x_late_ps=args.x_late_ps, reset_late_ps=args.reset_late_ps,
    )
    if res["verdict"] != "pass":
        raise SystemExit(1)
