"""Transistor-level ngspice verification of column 0 of routed 2-bank P30 ws4_array.

Uses the exact same coupled RCX extraction, receiver D-pin loads, and full relay
D/E/FAST/X + output read checker as wave-physical/int8/transient.py.
"""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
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
from surfing.wires.report import digest, extract
from .build import P30_ARCHIVE, p30_design_two_bank


PREFIX = "col0_"
# Eight 32-bit words packing {w[15:0], a[15:0]} (each 4x4-bit unsigned):
# covers 0, max 900, 511->512 all-10-bit toggle, repeated sums, and mixed nibbles.
WORDS = [
    0x0000_0000,  # sum = 0
    0xFFFF_FFFF,  # sum = 900
    0x0000_0000,  # sum = 0
    0xF79F_F79F,  # sum = 580
    0x16FF_1AFF,  # sum = 511
    0x26FF_1AFF,  # sum = 512 (all 10 bits flip!)
    0xEFFF_EFFF,  # sum = 871
    0xA5C3_5A3C,  # sum = 172
]


def terminals(folder, design):
    top = json.loads((folder / "mapped.json").read_text())["modules"]["ws4_array"]
    cells = {name: (kind.removeprefix(mapper.PREFIX), float(area))
             for name, kind, area in map(str.split, (folder / "cells.tsv").read_text().splitlines())}
    expected = {PREFIX + c["name"]: c["type"] for c in design["cells"]}
    found = {n: k for n, (k, _) in cells.items() if n.startswith(PREFIX)}
    if expected != found:
        raise ValueError(f"routed col0 differs from proved P30 design: {set(expected) ^ set(found)}")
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
        aliases[port] = port.replace("phase", "fast") + "_0"
        nets[port][aliases[port]] = "output"
    if len(launch_qs) != 32 or len(receivers) != 10:
        raise ValueError(f"expected 32 launches and 10 captures, got {len(launch_qs)}, {len(receivers)}")
    return nets, aliases, sum(cells[n][1] for n in expected), receivers, launch_qs


def _wiring_relaxed(spef, expected, aliases):
    head, *sections = re.sub(r"\[(\d+)\]", r"_\1", spef).split("\n*D_NET ")
    names = dict(re.findall(r"^(\*\d+) (\w+)$", head, re.M))
    by_pin = {pin: net for net, pins in expected.items() for pin in pins}
    selected, nets, nodes, net_names = [], {}, set(), {}
    for section in sections:
        conn, rest = section.split("\n*CAP\n")
        terminals_found = re.findall(r"^\*I (\*\d+):(\w+) ", conn, re.M)
        local = {by_pin[pin] for token, p in terminals_found if (pin := f"{names[token]}:{p}") in by_pin}
        if not local:
            continue
        key, = local
        net = names[conn.split()[0]]
        net_names[key] = net
        net_pins = dict(expected[key])
        for token, p in terminals_found:
            pin = f"{names[token]}:{p}"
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
                  widths_ps=None, eval_width_ps=None, read_ps=None):
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    design = p30_design_two_bank()
    timing = json.loads((folder / "pulses.json").read_text())
    liberty = Path(os.environ.get("SKY130HD", OPENROAD / "test/sky130hd")) / mapper.TT
    nets, aliases, area, receivers, launch_qs = terminals(folder, design)
    loads = int8_tr.receiver_loads(liberty, receivers)
    route, wire_ff = _wiring_relaxed((folder / "routed.spef").read_text(), nets, aliases)

    if period_ps is None:
        schedule = timing["scalar_schedule"]
        read = timing["scalar_read_ps"]
        launch_ps = timing["scalar_launch_ps"]
    else:
        launch_ps = timing["scalar_launch_ps"]
        cap_rows = [r["capture"] for r in timing["stages"][1]["relays"] if r["col"] == 0]
        cap_clk = round(median((c["clock_early_ps"] + c["clock_late_ps"]) / 2 for c in cap_rows))
        read = read_ps if read_ps is not None else (2 * period_ps + cap_clk - launch_ps)
        ew = eval_width_ps or 150
        schedule = dict(
            period_ps=period_ps, guard_ps=30, eval_width_ps=ew,
            phases_ps=phases_ps, eval_ps=eval_ps, widths_ps=widths_ps,
            stages=[dict(min_eval_ps=ew - 20, min_leaf_ps=w - 20,
                         x_late_ps=b["x_late_ps"], reset_late_ps=b["reset_late_ps"])
                    for w, b in zip(widths_ps, timing["stages"])],
        )

    expected = [sr_check.dot4(w) for w in WORDS]
    bits = generic_vectors.expected(design, WORDS)
    if generic_vectors.pack(design, bits) != expected:
        raise ValueError("relay bit expectations disagree with dot4 arithmetic")

    with TemporaryDirectory() as tmp:
        cand = Path(tmp)
        with tarfile.open(P30_ARCHIVE, "r:xz") as tf:
            tf.extractall(cand)
        hashes = {name: digest(folder / name) for name in
                  ("mapped.json", "routed.v", "routed.spef", "cells.tsv", "pulses.json")}
        hashes["pulse_relay.spice"] = digest(cand / "route/pulse_relay.spice")
        summary = dict(cell_area_um2=round(area, 6), sha256=hashes)
        meta = spice.stage(cand, (design, summary, *route), schedule, out, WORDS, bits, "tt", 5)

    deck = out / "run.sp"
    text = deck.read_text()
    for i, port in enumerate(design["outputs"]):
        label = f"Cout{i} {port} 0 "
        if text.count(label + "6f\n") != 1:
            raise ValueError(f"expected one receiver at {port}")
        text = text.replace(label + "6f\n", f"{label}{loads[port]:g}f\n")
    deck.write_text(text)
    meta["sha256"]["run.sp"] = digest(deck)
    meta.update(col=0, input_ports=design["inputs"], output_ports=design["outputs"],
                output_load_ff=loads, relay_counts=[15, 10], expected_words=expected,
                scalar_launch_ps=launch_ps, read_ps=read,
                boundary={key: pin for key, pin in aliases.items() if ":" not in key})
    (out / "meta.json").write_text(json.dumps(meta, indent=2, allow_nan=False) + "\n")

    spice.simulate(out)
    result = pulse_check.measure(meta, out / "trace.raw", read)
    (out / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(f"ngspice col0 @ {schedule['period_ps']} ps (read={read} ps): "
          f"verdict={result['verdict']}, margin_ps={result['margin_ps']}, "
          f"occupied_pj={result.get('occupied_pj')}, errors={result['errors']}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--period-ps", type=int)
    parser.add_argument("--phases-ps", type=int, nargs=2)
    parser.add_argument("--eval-ps", type=int, nargs=2)
    parser.add_argument("--widths-ps", type=int, nargs=2)
    parser.add_argument("--eval-width-ps", type=int, default=150)
    parser.add_argument("--read-ps", type=int)
    args = parser.parse_args()
    res = run_transient(args.route.resolve(), args.out.resolve(),
                        period_ps=args.period_ps, phases_ps=args.phases_ps,
                        eval_ps=args.eval_ps, widths_ps=args.widths_ps,
                        eval_width_ps=args.eval_width_ps, read_ps=args.read_ps)
    if res["verdict"] != "pass":
        raise SystemExit(1)
