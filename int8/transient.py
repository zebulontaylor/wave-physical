"""Check PE (1, 1) from the array's launch Q pins to its product D pins at TT."""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re

from surfing.extracted import network
from surfing.single_rail import generic_transient, generic_vectors, map as mapper, spice
from surfing.single_rail.route import OPENROAD
from surfing.wires.report import digest, extract


# The last PE has no forwarded operands, so each Q wire terminates inside the cut.
PREFIX = "pe3_"
PAIRS = [(0, 0), (-128, -128), (127, -128), (-1, 1),
         (-1, 1), (127, 127), (85, -86), (-128, -1)]


def terminals(folder, design):
    """Match every terminal of the proved design to its physical instance."""
    top = json.loads((folder / "mapped.json").read_text())["modules"]["int8_array"]
    cells = {name: (kind.removeprefix(mapper.PREFIX), float(area))
             for name, kind, area in map(str.split, (folder / "cells.tsv").read_text().splitlines())}
    expected = {PREFIX + c["name"]: c["type"] for c in design["cells"]}
    if expected != {n: k for n, (k, _) in cells.items() if n.startswith(PREFIX)}:
        raise ValueError("routed PE differs from the proved multiplier")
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
    for name, cell in top["cells"].items():
        if name.startswith(PREFIX):
            continue
        for pin, (bit,) in cell["connections"].items():
            if bit not in bits:
                continue
            net = bits[bit]
            if pin == "Q" and net in design["inputs"]:
                role = "output"
            elif pin == "D" and net in design["outputs"] and cells[name][0].startswith("dfxtp_"):
                role = "input"
                receivers[net] = cells[name][0]
            else:
                raise ValueError(f"unexpected boundary at {name}:{pin}")
            aliases[net] = f"{name}:{pin}"
            nets[net][aliases[net]] = role
    for port in design["phases"] + design["evaluates"]:
        aliases[port] = port.replace("phase", "fast") + "_3"
        nets[port][aliases[port]] = "output"
    if len(bits) != len(nets) or len(aliases) != sum(map(len, nets.values())):
        raise ValueError("inconsistent cut boundary")
    return nets, aliases, sum(cells[n][1] for n in expected), receivers


def wiring(spef, expected, aliases):
    """Retain complete RC trees. Treat aggressors outside the cut as quiet."""
    # The shared SPEF readers expect scalar identifiers, including on the roots.
    head, *sections = re.sub(r"\[(\d+)\]", r"_\1", spef).split("\n*D_NET ")
    names = dict(re.findall(r"^(\*\d+) (\w+)$", head, re.M))
    by_pin = {pin: net for net, pins in expected.items() for pin in pins}
    selected, nets, nodes, net_names = [], {}, set(), {}
    for section in sections:
        conn, rest = section.split("\n*CAP\n")
        terminals = re.findall(r"^\*I (\*\d+):(\w+) ", conn, re.M)
        local = {by_pin[pin] for token, p in terminals
                 if (pin := f"{names[token]}:{p}") in by_pin}
        if not local:
            continue
        key, = local
        net = names[conn.split()[0]]
        net_names[key] = net
        nets[net] = expected[key]
        caps, res = rest.split("\n*RES\n")
        nodes.update(node for line in res.splitlines() for node in line.split()[1:3])
        selected.append((conn, caps, res))
    if len(nets) != len(expected) or len(nets) != len(selected):
        raise ValueError("missing or merged extracted PE nets")

    reduced = [head]
    grounded = 0.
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
    probes = {key: "pin_" + key.lower().replace(":", "_") if ":" in key else key
              for key in aliases}
    pins = {pin: probes[key] for key, pin in aliases.items()}
    wires, stats = network.wires(dict(nets=nets), reduced, pins, coupled=True)
    stats.update(nets=len(nets), external_coupling_grounded_ff=round(grounded, 6))
    return (probes, wires, stats), {key: rc[net]["cap_ff"] for key, net in net_names.items()}


def receiver_loads(liberty, receivers):
    """Use the larger of the TT rise and fall D loads, as in the OpenSTA profile."""
    text = liberty.read_text()
    loads = {}
    for kind in set(receivers.values()):
        block = text.split(f'cell ("{mapper.PREFIX}{kind}") {{')[1].split('\n    }')[0]
        pin = block.split('pin ("D") {')[1].split('\n        }')[0]
        rise, fall = (float(re.search(rf"{edge}_capacitance : ([\d.]+);", pin)[1])
                      for edge in ("rise", "fall"))
        loads[kind] = 1000 * max(rise, fall)
    return {port: loads[kind] for port, kind in receivers.items()}


def prepare(build, out):
    candidate = build / "mul/physical/attempt_0"
    folder = build / "route/surf"
    timing = json.loads((folder / "pulses.json").read_text())
    design = json.loads((candidate / "design.json").read_text())
    proof = json.loads((candidate / "proof.json").read_text())
    liberty = Path(os.environ.get("SKY130HD", OPENROAD / "test/sky130hd")) / mapper.TT
    for path in (candidate / "design.json", liberty):
        if digest(path) != proof["sha256"][path.name]:
            raise ValueError(f"{path} changed since proof")
    nets, aliases, area, receivers = terminals(folder, design)
    loads = receiver_loads(liberty, receivers)
    route, wire_ff = wiring((folder / "routed.spef").read_text(), nets, aliases)
    rows = {r["name"]: r for r in timing["stages"][-1]["relays"]}
    for cell in design["cells"]:
        port = cell["pins"].get("X")
        if port in loads:
            row = rows[PREFIX + cell["name"]]
            if (row["capture"]["pin"] != aliases[port].replace(":", "/")
                    or abs(wire_ff[port] + loads[port] - row["x_load_ff"]) > .0001):
                raise ValueError(f"receiver or SPEF load differs from OpenSTA at {port}")
    words = [(a & 255) | (b & 255) << 8 for a, b in PAIRS]
    products = [a * b & 65535 for a, b in PAIRS]
    bits = generic_vectors.expected(design, words)
    if generic_vectors.pack(design, bits) != products:
        raise ValueError("relay values disagree with signed INT8 arithmetic")
    hashes = {name: digest(folder / name) for name in
              ("mapped.json", "routed.v", "routed.spef", "cells.tsv", "pulses.json")}
    hashes.update({k: proof["sha256"][k] for k in ("design.json", mapper.TT)})
    if not timing["passed"] or any(hashes[k] != timing["sha256"][k]
                                  for k in ("routed.v", "routed.spef", mapper.TT)):
        raise ValueError("expected a passing pulse schedule for this route and library")
    hashes["pulse_relay.spice"] = json.loads(
        (candidate / "route/summary.json").read_text())["sha256"]["pulse_relay.spice"]
    summary = dict(cell_area_um2=round(area, 6), sha256=hashes)
    out.mkdir(parents=True)
    meta = spice.stage(candidate, (design, summary, *route), timing["scalar_schedule"],
                       out, words, bits, "tt", 5)
    # The standalone deck uses a 6 fF external load. Here every wire ends at a DFF.
    deck = out / "run.sp"
    text = deck.read_text()
    for i, port in enumerate(design["outputs"]):
        label = f"Cout{i} {port} 0 "
        if text.count(label + "6f\n") != 1:
            raise ValueError(f"expected one receiver at {port}")
        text = text.replace(label + "6f\n", f"{label}{loads[port]:g}f\n")
    deck.write_text(text)
    meta["sha256"]["run.sp"] = digest(deck)
    meta.update(pe=3, input_ports=design["inputs"], output_ports=design["outputs"],
                output_load_ff=loads, relay_counts=proof["relays"], expected_words=products,
                scalar_launch_ps=timing["scalar_launch_ps"], read_ps=timing["scalar_read_ps"],
                boundary={key: pin for key, pin in aliases.items() if ":" not in key})
    generic_transient.inventory(meta)
    (out / "meta.json").write_text(json.dumps(meta, indent=2, allow_nan=False) + "\n")
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    out = args.out or args.build / "transient"
    meta = prepare(args.build, out)
    print(out, meta["interconnect"], flush=True)
    if args.prepare_only:
        return
    spice.simulate(out)
    result = generic_transient.measure(meta, out / "trace.raw", meta["read_ps"])
    result.update({k: meta[k] for k in ("pe", "corner", "supply_v", "temperature_c", "step_ps",
                  "data_slew_ps", "phase_slew_ps", "output_load_ff", "scalar_launch_ps",
                  "route_sha256", "sha256", "interconnect", "boundary")})
    result.update(pairs=PAIRS, meta_sha256=digest(out / "meta.json"))
    (out / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["verdict"], result["errors"], result["margin_ps"])
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
