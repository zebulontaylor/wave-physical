"""Assemble and verify four independent local-TX2 dots on a shared 64-bit interface."""

from collections import Counter
from hashlib import sha256
import re

from surfing.compact_rc.tile import operand
from surfing.compact_wire.run import carry_words
from surfing.factor_graph.circuit import circuit, run
from surfing.factor_graph.plan import certify, demand
from surfing.grouping.compact import reapply
from surfing.tile.run import rail, stimuli
from surfing.wires import build


def certify_tile(g):
    """Reduce each isolated quadrant to the exact local weighted-product certificate."""
    demand(g["name"] == "tile" and g["inputs"] == list(range(256))
           and len(g["outputs"]) == 40 and len(g["input_bits"]) == 256, "invalid tile boundary")
    count, rem = divmod(len(g["nodes"]), 4)
    demand(count and not rem, "unequal quadrant sizes")
    proofs = []
    for k in range(4):
        row, col = divmod(k, 2)
        external = [*range(16*row, 16*row+16), *range(32+16*col, 48+16*col)]
        local = [external.index(i) for i in g["input_bits"][64*k:64*k+64]]
        ids = {64*k+i: i for i in range(64)}
        nodes = []
        for n in g["nodes"][count*k:count*(k+1)]:
            demand(n["id"] == 256+k*count+len(nodes) and all(i in ids for i in n["args"]),
                   "nonlocal gate input")
            ids[n["id"]] = len(ids)
            nodes.append(dict(n, id=ids[n["id"]], args=[ids[a] for a in n["args"]]))
        pins = g["outputs"][10*k:10*k+10]
        demand(all(i in ids for i in pins), "nonlocal receiver")
        dot = dict(name="dot4", inputs=list(range(64)), input_bits=local, depth=g["depth"],
                   nodes=nodes, outputs=[ids[i] for i in pins])
        proofs.append(certify(dot))
    return proofs


def assemble(variant, *, carry=False, corner="tt", template=None):
    dot, local, area = circuit(variant, corner=corner)
    if template:
        demand(template["topology"] == variant and template["design"] == "dot4"
               and template["physical_kinds"] == local["physical_kinds"], "different dot template")
        dot["deck"] = reapply(dot["deck"], template)
        local = template
    graph = dot["graph"]
    certify(graph)
    count = len(graph["nodes"])

    def pair(k, i):
        return k*64+i if i < 64 else 256+count*k+i-64

    def rename(k, text):
        def translate(match):
            label, raw = match.groups()
            i = int(raw)
            if label == "d":
                j = operand(k, i)
            elif label == "Xtx":
                j = k*32+i
            elif label in ("Xrx", "q", "Cq"):
                j = k*10+i
            else:
                j = pair(k, i)
            return label+str(j)

        lines = re.sub(r"\b(Cwire[tn]|Xg|Xrx|Xtx|Cq|[tnfdq])(\d+)\b", translate, text)
        return re.sub(r"\b((?:Cwire|Cpad|[XCR])?[bp])0_", rf"\g<1>{k}_", lines)

    def instance(k, name):
        prefix = "X" if name.startswith("x") else "Cpad"
        return rename(k, prefix+name[len(prefix):]).lower()

    burst = run.analog("tile")
    words = carry_words() if carry else [*burst, burst[-1]]
    source = dict(dot["source"], words=words)
    times = [source["rise_ps"]+i*source["period_ps"] for i in range(len(words))]
    prefix, body = dot["deck"].split("Xb0_neg0 ", 1)
    body = "Xb0_neg0 "+body.split(".save ", 1)[0]
    prefix = prefix.replace("Connected SKY130 dot4", "Connected SKY130 tile")
    old = stimuli(range(32), dot["source"]["words"], times, source["period_ps"], dot["supply_v"])
    new = stimuli(range(64), words, times, source["period_ps"], dot["supply_v"])
    if prefix.count("\n".join(old)) != 1:
        raise ValueError("missing local stimulus")
    lines = [prefix.replace("\n".join(old), "\n".join(new))]
    g = dict(name="tile", inputs=list(range(256)), input_bits=[], nodes=[],
             outputs=[], depth=graph["depth"])
    pins = dict(root="clk", spines=[], leaves=[[] for _ in dot["pins"]["leaves"]],
                q=[f"q{i}" for i in range(40)])
    instances, tx_bits, groups = {}, [], []
    for k in range(4):
        lines.append(rename(k, body))
        instances.update({instance(k, name): (k, name) for name in local["cells"]})
        tx_bits.extend(operand(k, i) for i in range(32))
        groups.extend([pair(k, i) for i in bank] for bank in dot["groups"])
        g["input_bits"].extend(operand(k, i) for i in graph["input_bits"])
        g["nodes"].extend(dict(n, id=pair(k, n["id"]), args=[pair(k, i) for i in n["args"]])
                          for n in graph["nodes"])
        g["outputs"].extend(pair(k, i) for i in graph["outputs"])
        pins["spines"].append([rename(k, p) for p in dot["pins"]["taps"]])
        for target, bank in zip(pins["leaves"], dot["pins"]["leaves"], strict=True):
            target.extend(rename(k, p) for p in bank)
    pins["taps"] = pins["spines"][0]
    pins.update(inputs=list(map(rail, g["inputs"])), outputs=list(map(rail, g["outputs"])))
    saves = ["clk", *pins["q"], *(p for bank in pins["spines"]+pins["leaves"] for p in bank),
             *(p for i in range(256+4*count) for p in rail(i))]
    for i in range(0, len(saves), 24):
        lines.append(".save "+" ".join(f"v({p})" for p in saves[i:i+24])+"\n")
    lines.append(".save i(vdd)\n.control\n"+dot["deck"].split(".control\n")[1])
    deck = "".join(lines)
    certify_tile(g)
    actual = build.connectivity(deck)
    if (instances.keys() != actual["cells"].keys() or len(instances) != 4*len(local["cells"])
            or Counter(tx_bits) != Counter({i: 2 for i in range(64)})):
        raise ValueError("wrong tile membership")
    for name, (k, src) in instances.items():
        kind, conn = local["cells"][src]
        expected = {p: rename(k, node) for p, node in conn.items()}
        if actual["cells"][name] != [kind, expected]:
            raise ValueError(f"changed dot connections at {name}")
    masters = {name: local["physical_kinds"][src] for name, (_, src) in instances.items()}
    for key in ("profile", "control_profile", "topology", "ladder", "dense_spice_sha256",
                "narrow_spice_sha256", "wn", "tapered", "by_output"):
        actual[key] = local[key]
    actual.update(design="tile", physical_kinds=masters, deck_sha256=sha256(deck.encode()).hexdigest())
    d = dict(dot, deck=deck, name="tile", graph=g, groups=groups, tx_bits=tx_bits,
             pins=pins, source=source, instances=instances, generated=dict(dot["generated"], masters=masters))
    summary = dict(counts=Counter(masters.values()), widths=area["widths"],
                   occupied_um2={k: round(4*v, 4) for k, v in area["occupied_um2"].items()},
                   cell_area_um2=round(4*area["cell_area_um2"], 4), graph_sha256=run.graph_hash(g))
    return d, actual, summary
