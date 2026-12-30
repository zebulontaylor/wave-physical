"""Launch one or two physical pairs per generated transmitter."""

from itertools import groupby

from surfing.compile import emit


def banks(g):
    """Pack contiguous copies into TX2 cells with a single TX for odd tails."""
    emit.levels(g)
    bits = g["input_bits"]
    groups, tx_bits = [], []
    for bit, ids in groupby(range(len(bits)), key=bits.__getitem__):
        ids = list(ids)
        for start in range(0, len(ids), 2):
            groups.append(ids[start:start+2])
            tx_bits.append(bit)
    return groups, tx_bits


def design(g, rows, corner="tt", **options):
    """Use the ordinary mapper for logic and receivers, then resynthesize all timing banks."""
    groups, tx_bits = banks(g)
    logical = len(g["launch"])
    aliases = g["input_bits"]

    def expand(word):
        if type(word) is not int or not 0 <= word < 1 << logical:
            raise ValueError("word exceeds logical input width")
        return sum((word >> bit & 1) << i for i, bit in enumerate(aliases))

    physical = dict(g, launch=[f"pair_{i}" for i in g["inputs"]])
    del physical["input_bits"]
    d = emit.design(physical, [(expand(w), y) for w, y in rows], corner, **options)
    words = [w for w, _ in rows]
    src = dict(d["source"], words=words)
    period, rise = src["period_ps"], src["rise_ps"]
    times = [rise + period*i + d["data_offset_ps"] + period//5 for i in range(len(rows))]
    data = emit.stimuli(range(logical), words, times, period, d["supply_v"])[2:]
    leaves = [[f"f{ids[0]}" for ids in groups], *d["pins"]["leaves"][1:]]
    clocks, taps = emit.clock(leaves)
    pins = dict(d["pins"], leaves=leaves, spines=taps)
    tx = []
    for j, (ids, bit) in enumerate(zip(groups, tx_bits, strict=True)):
        name = "surf_tx2" if len(ids) == 2 else "surf_tx"
        outputs = " ".join(pin for i in ids for pin in emit.rail(i))
        tx.append(f"Xtx{j} d{bit} f{ids[0]} {outputs} vdd {name}")

    # Only launch sources, timing banks and probes depend on input duplication.
    deck = d["deck"]
    before = deck[:deck.index("Vd0 ")]
    logic = deck[deck.index("Xg"):deck.index(".save ")]
    after = deck[deck.index(".save i(vdd)"):]
    saves = ["clk", *pins["q"], *(p for bank in taps for p in bank),
             *(f"d{i}" for i in range(logical))]
    fast = {p for bank in leaves for p in bank}
    for i in range(len(aliases)+len(g["nodes"])):
        saves.extend(emit.rail(i))
        if f"f{i}" in fast:
            saves.append(f"f{i}")
    probes = [".save " + " ".join(f"v({p})" for p in saves[i:i+24])
              for i in range(0, len(saves), 24)]
    head = "\n".join([*data, *clocks, *tx, ""])
    if d["padfree"]:
        head = "\n".join(line for line in head.split("\n") if not line.startswith("Cpad"))
    text = before + head + logic + "\n".join(probes) + "\n" + after
    graph = emit.connectivity(text, interfaces=d.get("interfaces"))
    kinds = emit.generated_controls(text, graph, emit.LADDER)
    return dict(d, graph=g, source=src, deck=text, pins=pins, tx_bits=tx_bits,
                groups=groups, physical_kinds=kinds)
