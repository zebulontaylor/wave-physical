"""Attach launch latches, spine buffers and one uniform capture tree to a compiled graph."""

from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256

from surfing.compile import emit
from surfing.compile_route import route
from surfing.extracted.network import pin_names
from surfing.registered_route.run import HD, PINS
from surfing.wires import build

# SKY130 HD unithd sites (0.46 by 2.72 um). The custom cells occupy double-height sites.
SITES = dict(dlxtn_1=12, dfxtp_1=16, clkinv_2=4, clkinv_4=7, bufinv_16=24, clkbuf_4=6)


def core(d):
    """Build an unplaced core from emit.design without a floorplan or EDA tools."""
    graph = build.connectivity(d["deck"])
    kinds = d["physical_kinds"]
    counts = Counter(kinds.values())
    widths = graph["widths"]
    logic = counts.keys() & emit.ARITY.keys()
    controls = counts.keys() - emit.ARITY.keys()
    build.read_macros(emit.library(d["profile"], logic).read_text(), widths, logic)
    build.read_macros(emit.library("narrow", controls).read_text(), widths, controls)
    area = sum(widths[k] * n for k, n in counts.items()) * build.SITE
    return dict(
        graph,
        design=d["name"],
        profile=d["profile"],
        topology="compiled",
        physical_kinds=kinds,
        counts=dict(counts),
        padfree=d["padfree"],
        depth=d["graph"]["depth"],
        spines=len(d["pins"]["spines"]),
        deck_sha256=sha256(d["deck"].encode()).hexdigest(),
        cell_area_um2=round(area, 4),
    )


def banks(inputs, outputs, chains):
    """Use up to eight latch gates per buffer and two flops per capture leaf."""
    cells = {}
    groups = dict(launch=[], spine=[], capture=[])

    def add(name, kind, *signals):
        instance = "x" + name
        if instance in cells:
            raise ValueError(f"duplicate boundary instance {instance}")
        cells[instance] = [kind, dict(zip(PINS[kind], signals, strict=True))]
        group.append(instance)

    for k in range((inputs + 7) // 8):
        group = []
        gate = f"lc{k}"
        add(gate, "clkbuf_4", "clk", gate)
        for i in range(k * 8, min(inputs, k * 8 + 8)):
            # Invert twice to present the original data polarity to surf_tx.
            add(f"inv{i}", "clkinv_4", f"ext{i}", f"neg{i}")
            add(f"l{i}", "dlxtn_1", f"neg{i}", gate, f"lat{i}")
            add(f"boost{i}", "bufinv_16", f"lat{i}", f"d{i}")
        groups["launch"].append(group)

    for k in range(chains):
        group = []
        first, second, trunk = f"sp{k}_0", f"sp{k}_1", f"spine{k}"
        add(first, "clkbuf_4", "clk", first)
        add(second, "clkinv_4", first, second)
        add(trunk, "clkinv_4", second, trunk)
        groups["spine"].append(group)

    for k in range((outputs + 3) // 4):
        group = []
        root = f"caproot{k}"
        add(root, "clkbuf_4", "clk", root)
        for j in range(2):
            start = 4 * k + 2 * j
            if start >= outputs:
                break
            leaf = f"cap{k}_{j}"
            add(leaf + "b", "clkinv_4", root, leaf + "b")
            add(leaf, "clkinv_2", leaf + "b", leaf)
            for i in range(start, min(start + 2, outputs)):
                add(f"out{i}", "dfxtp_1", leaf, f"q{i}", f"out{i}")
        groups["capture"].append(group)
    return cells, groups


def device(name, kind, pins, master):
    """SPICE pin order follows the model, independent of JSON key order."""
    if kind in PINS:
        *inputs, output = (pins[key] for key in PINS[kind])
        return " ".join(["X" + name[1:], *inputs, "0 0 vdd vdd", output, kind])
    order = build.PINS["inv" if kind == "tree_inv" else kind].split()
    return " ".join(["X" + name[1:], *(pins[key] for key in order), "vdd", master])


def attach(d, source):
    """Return the connected graph, device lines and HD placement groups. Leave source untouched."""
    if (
        not d["padfree"]
        or source.get("topology") != "compiled"
        or source["design"] != d["name"]
        or source["profile"] != d["profile"]
        or source["physical_kinds"] != d["physical_kinds"]
    ):
        raise ValueError("expected the matching pad-free compiled core")
    original = build.connectivity(d["deck"])
    if any(source[k] != original[k] for k in ("ports", "cells", "nets", "branches")):
        raise ValueError("different core wiring")
    route.connected(d, source)
    inputs, outputs = emit.launch_ids(d["graph"])[-1] + 1, len(d["graph"]["outputs"])
    chains = len(d["pins"]["spines"])
    if chains != source["spines"] or source["depth"] != d["graph"]["depth"]:
        raise ValueError("different clock topology")
    logic = source["physical_kinds"]
    area = round(sum(source["widths"][k] for k in logic.values()) * build.SITE, 4)
    if area != source["cell_area_um2"] or Counter(logic.values()) != source["counts"]:
        raise ValueError("wrong core footprint")

    graph = deepcopy(source)
    cells, kinds = graph["cells"], graph["physical_kinds"]
    hd, groups = banks(inputs, outputs, chains)
    if hd.keys() & cells.keys():
        raise ValueError("HD name collides with core")
    for k in range(chains):
        for instance, pin in ((f"xb{k}_0", "a"), (f"xb{k}_neg0", "in")):
            if cells[instance][1][pin] != "clk":
                raise ValueError("different chain root")
            cells[instance][1][pin] = f"spine{k}"

    cells.update(hd)
    kinds.update({name: HD + kind for name, (kind, _) in hd.items()})
    graph["widths"].update({HD + kind: sites for kind, sites in SITES.items()})
    ports = dict(clk="input", clear="input")
    ports.update({f"ext{i}": "input" for i in range(inputs)})
    ports.update({f"out{i}": "output" for i in range(outputs)})
    nets = defaultdict(dict)
    devices = {}
    for name, (kind, pins) in cells.items():
        devices[name] = device(name, kind, pins, kinds[name])
        for pin, net in pins.items():
            if kind in PINS:
                role = "output" if pin == PINS[kind][-1] else "input"
            else:
                role = build.direction(kind, pin)
            nets[net][f"{name}:{pin}"] = role
    for net, role in ports.items():
        nets[net][net] = "output" if role == "input" else "input"
    unused = {net for net, pins in source["nets"].items() if len(pins) == 1}
    for net, pins in nets.items():
        if list(pins.values()).count("output") != 1 or (len(pins) == 1) != (net in unused):
            raise ValueError(f"missing or ambiguous connection on {net}")
    devices = dict(sorted(devices.items()))
    deck = "\n".join(devices.values()) + "\n"
    extra = round(sum(SITES[kind] for kind, _ in hd.values()) * build.SITE / 2, 4)
    graph.update(
        design=d["name"] + "_reg",
        topology="compiled_registered",
        ports=ports,
        nets=dict(nets),
        counts=dict(Counter(kinds.values())),
        source_deck_sha256=source["deck_sha256"],
        deck_sha256=sha256(deck.encode()).hexdigest(),
        core_cell_area_um2=area,
        boundary_area_um2=extra,
        cell_area_um2=round(area + extra, 4),
    )
    pin_names(graph)
    return dict(graph=graph, devices=devices, banks=groups)
