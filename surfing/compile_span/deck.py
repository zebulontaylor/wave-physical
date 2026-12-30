"""Rebuild timing banks, then attach explicit point-to-point data pin wires."""

from surfing.compile import emit
from surfing.extracted.check import gate_inputs
from surfing.tree.tree import MET2

from .plan import verify


def design(g, rows, proof, *, shift=0, corner="tt", **options):
    """Keep the baseline TX mapping, sources, observation window and cell profiles."""
    sparse = verify(g, proof)
    d = emit.design(g, rows, corner, **options)
    deck = d["deck"]
    head = deck[:deck.index("Xb0_neg0 ")]
    tail = deck[deck.index(".save i(vdd)"):]
    leaves = [d["pins"]["leaves"][0]] + [[] for _ in range(g["depth"])]
    bank = [0] * len(g["inputs"])
    for node in sparse["nodes"]:
        leaves[node["level"]].append(f'f{node["id"]}')
        bank.append(node["level"])
    clocks, taps = emit.clock(leaves)
    rx = [emit.pair(x, inv) for x, inv in zip(sparse["outputs"], g["output_invert"], strict=True)]
    pins = dict(d["pins"], leaves=leaves, spines=taps, outputs=rx)
    lines = [head, *clocks]
    saves = ["clk", *pins["q"], *(p for group in taps for p in group),
             *(p for group in leaves for p in group), *(f"d{i}" for i in range(len(g["launch"])))]

    def wire(source, pin, hops=1):
        # Split the metal-2 capacitance between the driver and this sink.
        r, c = (10 * hops * v for v in MET2)
        lines.extend([f"C{pin}a {source} 0 {c/2:.9g}f", f"R{pin} {source} {pin} {r:.9g}",
                      f"C{pin}b {pin} 0 {c/2:.9g}f"])
        saves.append(pin)
        return pin

    for line in deck.splitlines():
        if line.startswith("Xtx"):
            name, source, rest = line.split(" ", 2)
            pin = wire(source, f"pin_{name.lower()}_d")
            lines.append(f"{name} {pin} {rest}")
    for node in sparse["nodes"]:
        i = node["id"]
        args = []
        for (x, pair), inv in zip(gate_inputs(node), node["invert"], strict=True):
            args.extend(wire(p, name, bank[i]-bank[x])
                        for p, name in zip(emit.pair(x, inv), pair, strict=True))
        lines.append(f"Xg{i} {' '.join(args)} f{i} t{i} n{i} vdd {node['op']}")
    for j, (one, zero) in enumerate(rx):
        a = wire(one, f"pin_xrx{j}_one")
        b = wire(zero, f"pin_xrx{j}_zero")
        lines.extend([f"Xrx{j} {a} {b} clear q{j} vdd surf_rx", f"Cq{j} q{j} 0 6f"])
    for i in range(len(bank)):
        saves.extend(emit.rail(i))
    for k in range(0, len(saves), 24):
        lines.append(".save " + " ".join(f"v({p})" for p in saves[k:k+24]))
    lines.append(tail)
    text = "\n".join(line for block in lines for line in block.split("\n")
                     if not (d["padfree"] and line.startswith("Cpad")))
    kinds = emit.generated_controls(text, emit.connectivity(text), emit.LADDER)
    d = emit.layout(dict(d, deck=text, pins=pins, graph=sparse, physical_kinds=kinds))
    if shift:
        d["deck"] = move_launch(d, shift)
    d["annotation"] = dict(ideal=False, span=proof, wire_um_per_level=10, odd_launch_shift_ps=shift)
    return d


def move_launch(d, shift):
    """Move only the positive launch-tap inputs on odd words. Keep all falls fixed."""
    if shift not in (-20, 20):
        raise ValueError("expected a ±20 ps shift")
    src = d["source"]
    roots = [src["rise_ps"] + i*src["period_ps"] for i in range(len(src["words"]))]
    high = src.get("high_ps", src["period_ps"]/2)
    pulse = emit.source("inject", "inject 0", roots, high, [d["supply_v"]]*len(roots)).splitlines()
    for i in range(1, len(roots), 2):
        fields = pulse[i+1].split()
        for k in (1, 3):
            fields[k] = f"{float(fields[k].removesuffix('p'))+shift}p"
        pulse[i+1] = " ".join(fields)
    deck = d["deck"]
    for chain in d["pins"]["spines"]:
        tap = f"X{chain[0]} clk "
        if deck.count(tap) != 1:
            raise ValueError("missing launch tap")
        deck = deck.replace(tap, f"X{chain[0]} inject ")
    return deck.replace(".control\n", "\n".join([*pulse, ".save v(inject)", ".control", ""]))
