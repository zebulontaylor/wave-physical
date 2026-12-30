"""Omit a relay only if every firing path still has a preceding-level input."""

from collections import Counter, defaultdict
from hashlib import sha256
import json

from surfing.compile.emit import levels


# An XOR needs every operand. A majority can fire on any two, and a
# false AND on any one. Keep at least one adjacent input on each path.
EARLY = {"sxor": 1, "sxor3": 2, "smaj": 1, "sbuf": 0, "sand": 0}


def digest(graph):
    return sha256(json.dumps(graph, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def bind_source(g, report):
    """Require the successful, selected lowering and its final graph digest."""
    levels(g)
    source = digest(g)
    methods = {"RTL SAT", "weighted arithmetic and cell SAT", "weighted arithmetic, prefix and cell SAT"}
    selected = [c for c in report["candidates"] if c["status"] == "selected"]
    before = source
    if "duplication" in report:
        before = report["duplication"]["before_sha256"]
        methods = {s+" and launch equivalence" for s in methods}
    if (report["graph_sha256"] != source or report["name"] != g["name"]
            or report["proof"] not in methods or len(selected) != 1
            or selected[0]["key"] != report["selected"] or selected[0]["graph_sha256"] != before):
        raise ValueError("expected the matching successful lowering report")


def select(g):
    """Greedily claim free early pins in source ID order, including shared relays."""
    levels(g)
    sinks = defaultdict(list)
    nodes = {n["id"]: n for n in g["nodes"]}
    for i, n in nodes.items():
        for x in n["args"]:
            sinks[x].append(i)
    loads = Counter(g["outputs"])
    loads.update({x: len(ids) for x, ids in sinks.items()})
    receivers = set(g["outputs"])
    free = {i: EARLY[n["op"]] for i, n in nodes.items()}
    removed = []
    for i, node in nodes.items():
        if node["op"] != "sbuf" or i in receivers:
            continue
        x, = node["args"]
        extra = loads[i] - 1
        cost = Counter(sinks[i])
        if loads[x] + extra > 2 or any(free[j] < count for j, count in cost.items()):
            continue
        for j, count in cost.items():
            free[j] -= count
        loads[x] += extra
        removed.append(i)
    return removed


def contract(g, removed):
    """Replay an identity witness on both rails. IDs always refer to the source graph."""
    levels(g)
    if (not isinstance(removed, list) or any(type(i) is not int for i in removed)
            or removed != sorted(set(removed))):
        raise ValueError("expected ordered unique relay IDs")
    omit = set(removed)
    nodes = {n["id"]: n for n in g["nodes"]}
    if (not omit <= nodes.keys() or omit.intersection(g["outputs"])
            or any(nodes[i]["op"] != "sbuf" for i in omit)):
        raise ValueError("can omit only internal relays")

    # Map each old true rail to a retained ID and a polarity. The false
    # rail maps to its complement, including when the relay was inverted.
    aliases = {i: (i, False) for i in g["inputs"]}
    banks = [0] * len(aliases)
    compact = []
    loads = Counter()
    for i, node in nodes.items():
        args, mask = [], []
        for x, inv in zip(node["args"], node["invert"], strict=True):
            y, flip = aliases[x]
            args.append(y)
            mask.append(inv ^ flip)
        if i in omit:
            if node["args"][0] in omit:
                raise ValueError("adjacent omissions")
            aliases[i] = args[0], mask[0]
            continue
        spans = [node["level"] - banks[x] for x in args]
        if any(s not in (1, 2) for s in spans) or spans.count(2) > EARLY[node["op"]]:
            raise ValueError(f"gate {i} can fire on early inputs alone")
        new = len(banks)
        aliases[i] = new, False
        compact.append(dict(node, id=new, args=args, invert=mask))
        banks.append(node["level"])
        loads.update(args)
    outputs = [aliases[x][0] for x in g["outputs"]]
    loads.update(outputs)
    if any(loads[x] not in (1, 2) for x in range(len(banks))):
        raise ValueError("each pair must drive one or two loads")
    return dict(g, nodes=compact, outputs=outputs)


def certificate(g, removed=None):
    ids = select(g) if removed is None else removed
    return dict(source_sha256=digest(g), removed=ids, sparse_sha256=digest(contract(g, ids)))


def verify(g, proof):
    if set(proof) != {"source_sha256", "removed", "sparse_sha256"}:
        raise ValueError("unexpected relay witness fields")
    if digest(g) != proof["source_sha256"]:
        raise ValueError("witness belongs to a different source graph")
    sparse = contract(g, proof["removed"])
    if digest(sparse) != proof["sparse_sha256"]:
        raise ValueError("sparse graph digest differs")
    return sparse
