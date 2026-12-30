"""Build routed pipeline controls with the registered tile's TT signaling."""

import argparse
from collections import Counter, defaultdict
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from surfing.extracted import network
from surfing.readout import registered
from surfing.reference import check_cells, hd
from surfing.reference.reference import POWER
from surfing.tile import run
from surfing.wires import report

ROUTE = ROOT / "build/trials/pipe2d/route/tiledcompact_pipe"
ROUTE_SHA = {
    "routed.v": "949a66e1a5cddcf7f68787fcc9e642c17fead0861d5c774cddd34e43e89bcb88",
    "routed.spef": "b3fdd98951ff9e68276e09f1e41cebfb6ad3d6373482f6f32aeb6e579f6c7400",
}
CLKINV_SHA = "60dd71d55b34bc7c6209713d7bbff54c6b96a0e4e20b04557deba2c8f43282a0"


def stage(dest):
    """Add the clkinv_1 dummy load absent from the original HD reference."""
    ports = hd.stage(dest, "tt")
    name = "clkinv_1"
    path = dest / (hd.PREFIX + name + ".spice")
    if not path.is_file():
        with urlopen(f"{hd.HD}/cells/clkinv/{path.name}", timeout=30) as src:
            data = src.read()
        if sha256(data).hexdigest() != CLKINV_SHA:
            raise ValueError("unexpected clock inverter model")
        path.write_bytes(data)
    if hd.digest(path) != CLKINV_SHA:
        raise ValueError("changed clock inverter model")
    geometry = dict(n=dict(fingers=1, width_nm=420, max_width_nm=420, lengths_nm=[150]),
                    p=dict(fingers=2, width_nm=1680, max_width_nm=840, lengths_nm=[150]))
    cache = hd.CACHE
    try:
        hd.CACHE = dest
        ports[name], model = hd.translate(name, geometry)
    finally:
        hd.CACHE = cache
    (dest / "dummy.spice").write_text(model)
    return ports


def flat(text):
    """Give the bus pins identifiers understood by the scalar SPEF reader."""
    def port(match):
        group, number = match.groups()
        if group == "sums":
            return "out" + number
        return "ext" + str(int(number) + (32 if group == "cols" else 0))
    return re.sub(r"(rows|cols|sums)\[(\d+)\]", port, text)


def expected_values(logic, flops, word):
    """Evaluate the settled stage functions to predict every midpoint bit."""
    @cache
    def value(net):
        if net.startswith("ext"):
            return word >> int(net[3:]) & 1
        kind, inputs = logic[net]
        if kind.startswith("dfxtp_"):
            return value(inputs[0])
        return int(check_cells.truth(kind, [value(v) for v in inputs]))

    values = {name: value(ff["source"]) for name, ff in flops.items()}
    actual = sum(values[n] << ff["bit"] for n, ff in flops.items() if ff["bank"] == "result")
    if actual != run.graph.reference("tile", word):
        raise ValueError("settled route differs from the independent matrix product")
    return values


def route(ports, *, path=ROUTE, hashes=ROUTE_SHA, widths=None, words=None):
    if widths is None:
        widths = {"launch": 64, "midpoint": 84, "result": 40}
    if words is None:
        words = registered.operands("tile")
    if {k: hd.digest(path / k) for k in hashes} != hashes:
        raise ValueError("unexpected pipeline route")
    design = flat((path / "routed.v").read_text())
    spef = flat((path / "routed.spef").read_text())
    nets = defaultdict(dict)
    external = {"clk", *(f"ext{i}" for i in range(64)), *(f"out{i}" for i in range(40))}
    for net in external:
        nets[net][net] = "input" if net.startswith("out") else "output"
    cells, flops, logic = {}, {}, {}
    for kind, name, body in re.findall(hd.PREFIX + r"(\w+) (\w+) \(([^;]*)\);", design):
        pins = dict(re.findall(r"\.(\w+)\((\S+?)\)", body))
        nodes = POWER.copy()
        for pin, net in pins.items():
            endpoint = name + ":" + pin
            nets[net][endpoint] = "output" if pin in ("X", "Y", "Q") else "input"
            nodes[pin] = "pin_" + name.lower() + "_" + pin.lower()
        if name.startswith("clkload") and pins.keys() == {"A"}:
            output, = set(ports[kind]) - nodes.keys()
            nodes[output] = "open_" + name
        if name in cells or nodes.keys() != set(ports[kind]):
            raise ValueError(f"unexpected instance or pins for {name}")
        cells[name] = f"X{name} {' '.join(nodes[p] for p in ports[kind])} {kind}"
        if ports[kind][-1] in pins:
            data = ["D"] if kind.startswith("dfxtp_") else ports[kind][:ports[kind].index("VGND")]
            logic[pins[ports[kind][-1]]] = kind, [pins[p] for p in data]
        if kind.startswith("dfxtp_"):
            if pins["D"].startswith("ext"):
                bank, bit = "launch", int(pins["D"][3:])
            elif pins["Q"].startswith("out"):
                bank, bit = "result", int(pins["Q"][3:])
            else:
                match = re.fullmatch(r"(m\d+)_(\d+)", name)
                if not match:
                    raise ValueError(f"unexpected midpoint {name}")
                bank, bit = match[1], int(match[2])
                if bank == "m1" and "midpoint" in widths:
                    bank = "midpoint"
            flops[name] = dict(bank=bank, bit=bit, cell=kind, source=pins["D"],
                               d=nodes["D"], q=nodes["Q"], clk=nodes["CLK"])
    if len(cells) != design.count(hd.PREFIX) or len(flops) != sum(widths.values()):
        raise ValueError("incomplete cell coverage")
    for bank, width in widths.items():
        if sorted(f["bit"] for f in flops.values() if f["bank"] == bank) != list(range(width)):
            raise ValueError(f"incomplete {bank}")
    values = [expected_values(logic, flops, word) for word in words]
    for name, ff in flops.items():
        ff["expected"] = [v[name] for v in values]
    names = {p: p if p in external else "pin_" + p.lower().replace(":", "_")
             for pins in nets.values() for p in pins}
    if len(set(names.values())) != sum(map(len, nets.values())):
        raise ValueError("aliased pins")
    loads, _ = report.extract(spef, nets)
    wires, stats = network.wires({"nets": nets}, spef, names, coupled=True)
    stats.update(route_sha256=hashes, cells=len(cells), nets=len(nets), clock=loads["clk"],
                 connected_pins=len(names)-len(external), external_ports=len(external),
                 counts=Counter(line.split()[-1] for line in cells.values()))
    return [*cells.values(), *wires], flops, stats


def circuit(dest, period=2385):
    ports = stage(dest)
    elements, flops, stats = route(ports)
    return assemble(elements, flops, stats, registered.operands("tile"), period, 2)


def assemble(elements, flops, stats, useful, period, depth, *, batch=False):
    words = useful + [useful[-1]] * depth
    roots = [200 + i * period for i in range(len(words))]
    stop = roots[-1] + max(2600, period + 100)
    # Reuse the PWL ramps and loads, dropping the surfing SR receivers' clear net.
    sources = registered.stimulus_lines(words, period, period/2, -135, 64, 40)
    deck = check_cells.preamble("tt") + ['.include "dummy.spice"']
    deck += [s for s in sources if not s.startswith((".include", "Vclear"))] + elements
    saves = sorted({"clk", *(f"out{i}" for i in range(40)), *(f"ext{i}" for i in range(64)),
                    *(f[p] for f in flops.values() for p in ("clk", "d", "q"))})
    for i in range(0, len(saves), 24):
        deck.append(".save " + " ".join(f"v({n})" for n in saves[i:i+24]))
    deck += [".save i(vdd)", ".control", "set num_threads=1"]
    if batch:
        deck += [".endc", f".tran 5p {stop}p 0 5p", ".end", ""]
    else:
        deck += [f"tran 5p {stop}p 0 5p", "write trace.raw all", "rusage all", "quit", ".endc", ".end", ""]
    return "\n".join(deck), flops, dict(
        annotation=stats, source=dict(words=words, period_ps=period, rise_ps=200, stop_ps=stop),
        high_ps=period/2, data_offset_ps=-135, step_ps=5, ramp_ps=80, output_load_ff=6,
        supply_v=1.8, temperature_c=25, corner="tt",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--period", type=int, default=2385)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    args.work.mkdir(exist_ok=False)
    deck, _, meta = circuit(args.work, args.period)
    (args.work / "run.sp").write_text(deck)
    print(json.dumps(meta, indent=2), flush=True)
    if args.simulate:
        run.simulate(args.work)
