"""Generate coupled TT decks for FEC controls with real on-tile clocks."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from functools import cache
import json
from pathlib import Path
import re
from urllib.request import urlopen

from surfing.compile import emit
from surfing.extracted import network
from surfing.extracted.run import simulate
from surfing.fec import forney, streams
from surfing.readout import registered
from surfing.reference import check_cells, hd
from surfing.reference.reference import POWER
from surfing.wires import report

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DESIGNS = {
    "fec4": ("fec4d2", "fec4_pipe", "fec4_wave"),
    "pow3": ("pow3d2", "fec_pow3_pipe", "fec_pow3_wave"),
    "pow3x4": ("pow3d2b", "fec_pow3_pipe", "fec_pow3_wave"),
    "pow3d4": ("pow3d4", "fec_pow3_pipe", "fec_pow3_wave"),
}
WIDE = {"pow3x4", "pow3d4"}
USEFUL = 8


def banks(name):
    if name == "pow3d4":
        return ("launch", "terms", "mid", "last", "result")
    return ("launch", "mid", "result")


def vectors(name):
    top = DESIGNS[name][2]
    if name == "fec4":
        graph, rows = streams.check(top, streams.read(streams.HERE/"stream.json"))
    else:
        graph, rows = forney.check(top, streams.read(forney.EVIDENCE))
    if len(rows["holdout"]) != USEFUL:
        raise ValueError("wrong locked stream")
    return graph, rows["holdout"]


def flat(text):
    """Keep every bus bit unique in the scalar SPEF parser."""
    def bit(match):
        key, index = match.groups()
        prefix = {"data": "ext", "result": "out", "mid": "mid", "mid0": "mid"}.get(key, f"bus_{key}_")
        return prefix + index

    return re.sub(r"(\w+)\[(\d+)\]", bit, text)


def models(work, kinds):
    """Bind additional HD models to their measured GDS geometry."""
    ports = {}
    original = hd.CACHE
    try:
        hd.CACHE = work
        bodies = []
        for k, cell in streams.read(HERE/"geometry.json").items():
            if k not in kinds:
                continue
            path = work/(hd.PREFIX+k+".spice")
            if not path.exists():
                url = f"{hd.HD}/cells/{k.split('_')[0]}/{path.name}"
                with urlopen(url, timeout=30) as src:
                    path.write_bytes(src.read())
            if hd.digest(path) != cell["spice"]:
                raise ValueError(f"wrong {k} model")
            ports[k], body = hd.translate(k, cell)
            bodies.append(body)
        (work/"forney.spice").write_text("\n".join(bodies))
    finally:
        hd.CACHE = original
    return ports


def function(kind, bits):
    if kind == "mux2_1":
        return bits[bits[2]]
    if kind == "xnor3_1":
        return 1 ^ bits[0] ^ bits[1] ^ bits[2]
    if kind == "and3_1":
        return all(bits)
    if kind == "nor2b_1":
        return (not bits[0]) and bits[1]
    if kind == "o21ai_0":
        return not ((bits[0] or bits[1]) and bits[2])
    if kind in ("a21o_1", "a21oi_1"):
        return ((bits[0] and bits[1]) or bits[2]) ^ int(kind == "a21oi_1")
    return check_cells.truth(kind, bits)


def settled(name, logic, flops, rows):
    """Propagate each source word and ensure every input path crosses the intended banks."""
    for word, answer in rows:
        @cache
        def value(net):
            if net.startswith("ext"):
                return word >> int(net[3:]) & 1, -1
            kind, args = logic[net]
            values, depths = zip(*(value(x) for x in args))
            stage, = set(depths)
            if kind.startswith("dfxtp_"):
                return values[0], stage+1
            return int(function(kind, values)), stage

        out = 0
        for pin in flops.values():
            actual, depth = value(pin["net"])
            if pin["bank"] != banks(name)[depth]:
                raise ValueError("bypassed or extra register")
            pin["expected"].append(actual)
            if pin["bank"] == "result":
                out |= actual << pin["bit"]
        if out != answer:
            raise ValueError("mapped cells disagree with the FEC reference")


def layout(name, work, rows):
    trial, top, _ = DESIGNS[name]
    path = ROOT/"build/trials"/trial/"route"/top
    meta = streams.read(path/"trial.json")
    sizes = dict(zip(("launch", "result", "mid"), meta["bits"], strict=True))
    if name == "pow3d4":
        if sizes["mid"] != 164:
            raise ValueError("changed D4 intermediate bus")
        sizes.update(terms=55, mid=77, last=32)
    hashes = {k: hd.digest(path/k) for k in ("routed.v", "routed.spef")}
    if any(meta["sha256"][k] != v for k, v in hashes.items()) or meta["top"] != top:
        raise ValueError("route hash mismatch")
    v, spef = [flat((path/file).read_text()) for file in hashes]
    external = {"clk", *(f"ext{i}" for i in range(sizes["launch"])),
                *(f"out{i}" for i in range(sizes["result"]))}
    nets = defaultdict(dict)
    for p in external:
        nets[p][p] = "input" if p.startswith("out") else "output"
    ports = hd.stage(work, "tt")
    if name.startswith("pow3"):
        ports.update(models(work, set(re.findall(hd.PREFIX+r"(\w+)", v))))
    logic, flops, kinds, devices = {}, {}, {}, []
    for kind, inst, body in re.findall(hd.PREFIX + r"(\w+) (\w+) \(([^;]*)\);", v):
        pins = dict(re.findall(r"\.(\w+)\((\S+?)\)", body))
        nodes = POWER.copy()
        for pin, net in pins.items():
            nets[net][inst+":"+pin] = "output" if pin in ("X", "Y", "Q") else "input"
            nodes[pin] = "pin_" + inst.lower() + "_" + pin.lower()
        if inst.startswith("clkload") and pins.keys() == {"A"}:
            output, = set(ports[kind])-nodes.keys()
            nodes[output] = "open_" + inst
        if inst in kinds or nodes.keys() != set(ports[kind]):
            raise ValueError(f"unknown instance or pins at {inst}")
        kinds[inst] = kind
        devices.append(f"X{inst} {' '.join(nodes[p] for p in ports[kind])} {kind}")
        if ports[kind][-1] in pins:
            keys = ["D"] if kind.startswith("dfxtp_") else ports[kind][:ports[kind].index("VGND")]
            logic[pins[ports[kind][-1]]] = kind, [pins[p] for p in keys]
        if kind.startswith("dfxtp_"):
            if pins["D"].startswith("ext"):
                bank, bit = "launch", int(pins["D"][3:])
            elif pins["Q"].startswith("mid"):
                bank, bit = "mid", int(pins["Q"][3:])
            elif pins["Q"].startswith("bus_terms_"):
                bank, bit = "terms", int(pins["Q"].removeprefix("bus_terms_"))
            elif pins["Q"].startswith("bus_mid1_"):
                bank, bit = "last", int(pins["Q"].removeprefix("bus_mid1_"))
            else:
                bank, bit = "result", int(pins["Q"].removeprefix("out"))
            if kind != ("dfxtp_4" if name in WIDE and bank == "launch" else "dfxtp_1"):
                raise ValueError(f"unexpected register size at {inst}")
            flops[inst] = dict(bank=bank, bit=bit, d=nodes["D"], q=nodes["Q"], clk=nodes["CLK"],
                               net=pins["Q"], expected=[])
    if len(devices) != v.count(hd.PREFIX) or len(flops) != meta["clock_sinks"]:
        raise ValueError("missing route instances")
    if name.startswith("pow3"):
        # The mapper pruned unused entries in the original midpoint bus.
        for stage in banks(name)[1:-1]:
            mid = sorted((f for f in flops.values() if f["bank"] == stage), key=lambda f: f["bit"])
            for i, f in enumerate(mid):
                f["bit"] = i
    for b, n in sizes.items():
        if sorted(f["bit"] for f in flops.values() if f["bank"] == b) != list(range(n)):
            raise ValueError(f"incomplete {b} bank")
    settled(name, logic, flops, rows)
    names = {p: p if p in external else "pin_" + p.lower().replace(":", "_")
             for pins in nets.values() for p in pins}
    if len(set(names.values())) != sum(map(len, nets.values())):
        raise ValueError("aliased SPEF endpoint")
    rc, _ = report.extract(spef, nets)
    wires, stats = network.wires({"nets": nets}, spef, names, coupled=True)
    clock = {}
    for net, pins in nets.items():
        if net != "clk" and not net.startswith("clknet_"):
            continue
        driver, = [p for p, role in pins.items() if role == "output"]
        sinks = {names[p]: kinds[p.split(":")[0]] for p, role in pins.items() if role == "input"}
        clock[net] = dict(driver=None if net == "clk" else kinds[driver.split(":")[0]],
                          pin=names[driver], sinks=sinks, wire_ff=rc[net]["cap_ff"])
    if (sum(1 for net in clock.values() if net["driver"]) != meta["clock_buffers"]
            or {f["clk"] for f in flops.values()} != {
                p for row in clock.values() for p, k in row["sinks"].items() if k.startswith("dfxtp_")
            }):
        raise ValueError("missing clock buffers or flop pins")
    annotation = dict(**stats, trial=trial, trial_sha256=hd.digest(path/"trial.json"),
                      route_sha256=hashes, area_um2=meta["area_um2"], cells=Counter(kinds.values()),
                      widths=sizes, pins=len(names), nets=len(nets), clock=clock, output_load_ff=6)
    return [*devices, *wires], flops, external, annotation


def circuit(work, name, period, phase):
    graph, rows = vectors(name)
    cells, flops, external, meta = layout(name, work, rows)
    depth = len(banks(name))-1
    words = [w for w, _ in rows] + [rows[-1][0]]*max(3, depth)
    high = period/2
    if not high-period+40 <= phase <= -40:
        raise ValueError("external data must change in the low phase")
    tail = max(5*period, (10+2*graph["depth"])*emit.PERIOD_PS["tt"]//6)
    stop = 200+(len(words)-1)*period+tail
    stimulus = registered.stimulus_lines(words, period, high, phase, meta["widths"]["launch"], 10)
    deck = check_cells.preamble("tt")
    if name.startswith("pow3"):
        deck.append('.include "forney.spice"')
    deck.extend(s for s in stimulus if not s.startswith((".include", "Vclear")))
    deck.extend(cells)
    names = sorted({*external, *(f[p] for f in flops.values() for p in ("clk", "d", "q")),
                    *(c["pin"] for c in meta["clock"].values()),
                    *(p for c in meta["clock"].values() for p in c["sinks"])})
    for i in range(0, len(names), 24):
        deck.append(".save " + " ".join(f"v({n})" for n in names[i:i+24]))
    deck.extend([".save i(vdd)", ".control", "set num_threads=1", ".endc",
                 f".tran 5p {stop}p 0 5p", ".end", ""])
    src = dict(words=words, period_ps=period, high_ps=high, rise_ps=200, stop_ps=stop)
    row = dict(name=name, source=src, supply_v=1.8, temperature_c=25, step_ps=5, corner="tt",
               cycles=depth, useful=USEFUL, high_ps=high, data_offset_ps=phase, ramp_ps=80,
               annotation=meta, expected=[y for _, y in rows], signals=len(names)+1,
               stream_sha256=hd.digest(streams.HERE/graph["name"]/"holdout.hex"))
    return "\n".join(deck), flops, row


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=DESIGNS)
    parser.add_argument("work", type=Path)
    parser.add_argument("--period", type=int, required=True)
    parser.add_argument("--phase", type=int, required=True)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    args.work.mkdir(exist_ok=False)
    text, _, row = circuit(args.work, args.name, args.period, args.phase)
    (args.work/"run.sp").write_text(text)
    print(json.dumps({k: row[k] for k in ("name", "source", "signals")}), flush=True)
    if args.simulate:
        simulate(args.work)
