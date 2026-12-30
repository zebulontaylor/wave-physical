"""Connect four routed two-pair dot products to shared held inputs and clock."""

from collections import Counter
import re

from surfing.compact.design import circuit as compact
from surfing.compact_rc.deck import ROUTE, design
from surfing.wires.build import connectivity


DOT = ROUTE.parent / "dot4_inset"


def operand(k, i):
    """Each row and column supplies sixteen bits to both of its dots."""
    row, col = divmod(k, 2)
    return 16*row + i if i < 16 else 32 + 16*col + i-16


def rail(k, i):
    return 64*k + i if i < 64 else 256 + 242*k + i-64


def remap(k, line):
    # Only top-level device names and nodes carry quadrant-specific indices.
    def replace(match):
        prefix, s = match.groups()
        i = int(s)
        if prefix == "d":
            i = operand(k, i)
        elif prefix == "Xtx":
            i += k*32
        elif prefix in ("q", "Cq", "Xrx"):
            i += k*10
        else:
            i = rail(k, i)
        return prefix+str(i)

    line = re.sub(r"\b(Cwire[tn]|Xg|Xrx|Xtx|Cq|[tnfdq])(\d+)\b", replace, line)
    return re.sub(r"\b((?:Cwire|Cpad|[XCR])?[bp])0_", rf"\g<1>{k}_", line)


def circuit(period=480, corner="tt", *, source=DOT):
    """Keep all timing branches, gate types and pad loads of each local dot."""
    dot, _ = design(source, corner)
    return assemble(dot, period)


def assemble(dot, period):
    """Use the compact tile's stimulus and the standalone dot's devices."""
    layout = connectivity(dot["deck"])
    d = compact("cut2", period, corner=dot["corner"])
    graph = dot["graph"]
    if (len(graph["inputs"]), len(graph["nodes"]), len(graph["outputs"])) != (64, 242, 10):
        raise ValueError("expected a cut2 dot")
    local = dot["deck"].split("Xb0_neg0 ", 1)[1].split(".save ", 1)[0]
    local = "Xb0_neg0 " + local
    lines = [d["deck"].split("Xb0_neg0 ", 1)[0]]
    groups, tx_bits, instances = [], [], {}
    pins = dict(root="clk", q=[f"q{i}" for i in range(40)], spines=[],
                leaves=[[] for _ in dot["pins"]["leaves"]])
    g = dict(name="tile", inputs=list(range(256)), input_bits=[],
             outputs=[], depth=graph["depth"], nodes=[])
    for k in range(4):
        lines.append(remap(k, local))
        for name in layout["cells"]:
            ident = remap(k, "X"+name[1:] if name.startswith("x") else "Cpad"+name[4:])
            instances[ident.lower()] = [k, name]
        tx_bits.extend(operand(k, i) for i in range(32))
        groups.extend([rail(k, i) for i in group] for group in dot["groups"])
        g["input_bits"].extend(operand(k, i) for i in graph["input_bits"])
        g["nodes"].extend(dict(n, id=rail(k, n["id"]), args=[rail(k, i) for i in n["args"]])
                          for n in graph["nodes"])
        g["outputs"].extend(rail(k, i) for i in graph["outputs"])
        pins["spines"].append([remap(k, pin) for pin in dot["pins"]["taps"]])
        for bank, subset in zip(pins["leaves"], dot["pins"]["leaves"], strict=True):
            bank.extend(remap(k, pin) for pin in subset)
    for key in ("inputs", "outputs"):
        pins[key] = [[f"t{i}", f"n{i}"] for i in g[key]]
    pins["taps"] = pins["spines"][0]
    saves = ["clk", *pins["q"], *(p for bank in pins["spines"] for p in bank),
             *(p for bank in pins["leaves"] for p in bank),
             *(f"{p}{i}" for i in range(1224) for p in ("t", "n"))]
    for i in range(0, len(saves), 24):
        lines.append(".save " + " ".join(f"v({p})" for p in saves[i:i+24])+"\n")
    lines.append(".save i(vdd)\n.control\n" + d["deck"].split(".control\n", 1)[1])
    text = "".join(lines)
    physical = connectivity(text)
    if instances.keys() != physical["cells"].keys() or len(instances) != 4*len(layout["cells"]):
        raise ValueError("replicated instances do not match the local cells")
    if sorted(Counter(tx_bits).values()) != [2]*64:
        raise ValueError("each input must feed exactly two launchers")
    for name, (k, local_name) in instances.items():
        kind, nodes = layout["cells"][local_name]
        expected = {pin:remap(k, node) for pin, node in nodes.items()}
        if physical["cells"][name] != [kind, expected]:
            raise ValueError(f"changed cell connections at {name}")
    return dict(d, deck=text, instances=instances, groups=groups, tx_bits=tx_bits, pins=pins, graph=g)
