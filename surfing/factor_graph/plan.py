"""Assign traveling pulses to a four-product compressor tree and certify its integer sum."""

from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]/"wave-array/surfing"))
from optimized import FUSED, Fused
from prove import demand


@dataclass(frozen=True)
class Schedule:
    """Map arithmetic levels to taps after TX tap zero.

    A stride of two permits one omitted relay. Gaps reaching keep_long
    retain every intermediate relay. Each entry in extend reduces the
    early-read allowance for that output bit. Each relay is a pair of
    original driver ID and destination tap. Ladder sizes are in 10 nm.
    """
    taps: tuple
    stride: int = 2
    lead: int = 2
    extend: tuple = ()
    pads: bool = False
    halves: tuple = FUSED
    keep_long: int | None = None
    relays: tuple = ()
    profile: str = "tight"
    ladder: tuple = (55, 55, 80, 95, 115)


def late_carries(ladder, relays=()):
    return Schedule((1, 2, 3, 4, 5, 6, 7, 7, 8, 8, 9), keep_long=3,
                    halves=(0, 0, 0, 0, 0, 0, 5, 0, 0, 0), extend=(2, 2, 1),
                    relays=relays, ladder=ladder)


VARIANTS = {
    "cut2": Schedule(tuple(range(1, 12)), stride=1, pads=True),
    "guard": late_carries((55, 55, 80, 95, 95, 80, 70, 70, 95, 55, 55, 95)),
    "phase": late_carries((55, 55, 80, 95, 95, 55, 50, 50, 50, 115, 115, 50)),
    "repaired": late_carries((55, 55, 80, 95, 95, 80, 70, 70, 95, 70, 55, 50),
                             relays=((121, 2), (235, 7), (239, 6), (246, 8), (247, 8))),
    "balanced": late_carries((55, 55, 80, 95, 95, 80, 80, 80, 95, 115)),
    "late": late_carries((55, 55, 80, 95, 95, 70, 55, 55, 95, 115)),
    "tail": Schedule((1, 2, 3, 4, 4, 5, 6, 7, 7, 8, 9), keep_long=5,
                     ladder=(55, 55, 80, 95, 55, 70, 70, 95, 115)),
    "early": Schedule((1, 2, 3, 4, 4, 5, 6, 6, 7, 8, 9)),
    "fold9": Schedule((1, 2, 3, 4, 4, 5, 6, 7, 7, 8, 9),
                      ladder=(55, 55, 80, 95, 55, 55, 70, 95, 115)),
}
VARIANTS["folded"] = replace(VARIANTS["repaired"], profile="folded")


@lru_cache(maxsize=None)
def arithmetic(halves):
    """Keep both launch pairs for each bit and discard proof-only copies."""
    tree = Fused("dot4", halves)
    outputs = tree.products(1, 4, 4, 10)
    net = tree.finish(outputs)
    copies = [n for n in net["nodes"] if n["level"] == 1]
    demand(len(copies) == 64 and all(n["op"] == "sbuf" for n in copies), "unexpected TX bank")
    return net, copies


def schedule(plan):
    """Share each delay chain between the sum and carry of the same compressor."""
    net, copies = arithmetic(plan.halves)
    taps = plan.taps
    demand(len(taps) == net["depth"]-1 and taps[0] == 1, "missing level")
    demand(all(b-a in (0, 1) for a, b in zip(taps, taps[1:])), "unordered taps")
    demand(plan.stride in (1, 2), "unsupported tap spacing")
    demand(0 <= plan.lead <= 2 and len(plan.extend) <= 10
           and all(0 <= k <= plan.lead for k in plan.extend), "invalid endpoint schedule")
    inputs = list(range(len(copies)))
    bits = [n["args"][0] for n in copies]
    roots = {n["id"]: i for i, n in enumerate(copies)}
    levels = [0]*len(copies)
    nodes, aligned = [], {}

    def gate(level, op, args):
        i = len(levels)
        nodes.append(dict(id=i, level=level, op=op, args=args))
        levels.append(level)
        return i

    def align(i, target, stride):
        if plan.keep_long is not None and target-levels[i] >= plan.keep_long:
            stride = 1
        while target-levels[i] > stride:
            i = gate(levels[i]+stride, "sbuf", [i])
        return i

    for n in net["nodes"][len(copies):]:
        args = tuple(n["args"])
        if n["op"] == "sbuf":
            roots[n["id"]] = roots[args[0]]
            continue
        level = taps[n["level"]-2]
        if args not in aligned:
            aligned[args] = [align(roots[j], level, plan.stride) for j in args]
        roots[n["id"]] = gate(level, n["op"], aligned[args])

    # A stored bit may lead the last carry by at most plan.lead taps.
    extras = plan.extend+(0,)*(len(net["outputs"])-len(plan.extend))
    outputs = [align(roots[i], taps[-1]-plan.lead+extra+1, 1)
               for i, extra in zip(net["outputs"], extras, strict=True)]
    graph = dict(name="dot4", inputs=inputs, input_bits=bits, nodes=nodes, outputs=outputs, depth=taps[-1])
    order(graph, nodes)
    if plan.relays:
        insert_relays(graph, dict(plan.relays))
    return graph


def insert_relays(g, relays):
    """Delay all uses of selected driver IDs in the original dot."""
    adjusted = []
    remap = {i: i for i in g["inputs"]}
    for n in g["nodes"]:
        key = n["id"]
        adjusted.append(dict(n, args=[remap[a] for a in n["args"]]))
        if key in relays:
            target = relays.pop(key)
            demand(n["level"] <= target and key not in g["outputs"], "invalid relay source")
            adjusted.append(dict(id=-key, args=[key], op="sbuf", level=target))
            remap[key] = -key
        else:
            remap[key] = key
    demand(not relays, "unknown relay source")
    order(g, adjusted)


def order(g, nodes):
    """Keep same-tap dependencies in emission order and renumber by tap."""
    remap = {i: i for i in g["inputs"]}
    ordered = []
    for n in sorted(nodes, key=lambda item: item["level"]):
        i = remap[n["id"]] = len(remap)
        ordered.append(dict(n, id=i, args=[remap[a] for a in n["args"]]))
    g.update(nodes=ordered, outputs=[remap[i] for i in g["outputs"]])


def certify(g):
    """Substitute exact half/full-adder identities backward from the ten outputs."""
    demand(g["name"] == "dot4" and g["inputs"] == list(range(64)) and g["input_bits"] == [i//2 for i in range(64)],
           "bad TX mapping")
    levels = [0]*64
    path = [0]*64
    same = [0]*64
    widths, spans = Counter(), Counter()
    loads = Counter(g["outputs"])
    arity = dict(sbuf=1, sand=2, sxor=2, sxor3=3, smaj=3)
    pairs = {}
    for node in g["nodes"]:
        i, op, args, t = (node[key] for key in ("id", "op", "args", "level"))
        demand(i == len(levels) and levels[-1] <= t <= g["depth"], "bad gate order")
        demand(op in arity and arity[op] == len(args) == len(set(args)), "bad gate arity")
        demand(all(0 <= j < i and 0 <= t-levels[j] <= 2 for j in args), "bad gate edge")
        demand((t == 1 and op == "sand" and max(args) < 64) or (t > 1 and min(args) >= 64),
               "unexpected product level")
        same.append(1+max((same[j] for j in args if t == levels[j]), default=0))
        path.append(1+max(path[j] for j in args))
        levels.append(t)
        widths[t] += 1
        spans.update(t-levels[j] for j in args)
        loads.update(args)
        if op in ("sxor", "sxor3"):
            demand(tuple(args) not in pairs, "duplicate compressor")
            pairs[tuple(args)] = i
    demand(1 <= max(widths.values()) <= 64 and max(same) <= 2, "pulse capacity exceeded")
    demand(set(widths) == set(range(1, g["depth"]+1)), "missing tap")
    demand(len(g["outputs"]) == len(set(g["outputs"])) == 10 and
           all(64 <= i < len(levels) and levels[i] >= g["depth"]-2 for i in g["outputs"]),
           "bad receiver bank")
    demand(all(loads[i] == 2 if i < 64 else 1 <= loads[i] <= 2 for i in range(len(levels))),
           "bad physical fanout")

    weights = Counter({i: 1 << k for k, i in enumerate(g["outputs"])})
    terms = Counter()
    for n in reversed(g["nodes"]):
        i, op, args = n["id"], n["op"], n["args"]
        if op in ("sxor", "sxor3"):
            continue
        weight = weights.pop(i, 0)
        demand(weight > 0, "unresolved gate")
        if n["level"] == 1:
            a, b = (g["input_bits"][j] for j in args)
            terms[a, b] += weight
        elif op == "sbuf":
            weights[args[0]] += weight
        else:
            total = pairs.pop(tuple(args), None)
            demand(total is not None and weight == 2*weights.pop(total, 0), "wrong carry")
            for j in args:
                weights[j] += weight//2
    reference = {(4*k+a, 16+4*k+b): 1 << (a+b)
                 for k in range(4) for a in range(4) for b in range(4)}
    demand(not pairs and not weights and terms == reference, "wrong weighted partial products")
    return dict(terms=len(terms), max_sum=sum(terms.values()), depth=max(path),
                tap_loads=list(widths.values()), receiver_taps=[levels[i] for i in g["outputs"]],
                edge_counts={str(k): n for k, n in sorted(spans.items())}, max_chain=max(same))
