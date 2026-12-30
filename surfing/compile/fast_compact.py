"""Replace selected pulse relays with direct wires before assigning FAST."""

from collections import Counter
from . import emit


def signature(g):
    """Number identical computations in order, ignoring relay IDs and rail swaps."""
    pairs = [(i, False) for i in g.get("input_bits", g["inputs"])]
    logic = []
    def source(i, inv):
        name, swapped = pairs[i]
        return name, swapped ^ inv
    for node in g["nodes"]:
        args = tuple(source(i, inv) for i, inv in zip(node["args"], node["invert"], strict=True))
        if node["op"] == "sbuf":
            pairs.append(args[0])
        else:
            logic.append((node["op"], args))
            pairs.append((len(g["inputs"]) + len(logic) - 1, False))
    return logic, [source(i, inv) for i, inv in zip(g["outputs"], g["output_invert"], strict=True)]


def compact(g, mode="all"):
    """Remove at most one internal relay from each chain with a private input.

    A shared input could acquire extra loads. Keep the final driver of every
    receiver and at least one cell per level to preserve the timing spine.
    """
    if mode not in ("chains", "all") or g.get("relay_edges"):
        raise ValueError("expected an original graph and a single relay pass")
    layers = emit.levels(g)
    remaining = list(map(len, layers))
    nodes = {n["id"]: n for n in g["nodes"]}
    fanout = Counter(g["outputs"])
    chained = set()
    for n in g["nodes"]:
        fanout.update(n["args"])
        if n["op"] == "sbuf":
            chained.add(n["args"][0])

    skipped = set()
    for i, node in nodes.items():
        if (node["op"] != "sbuf" or i in g["outputs"] or remaining[node["level"]] < 2
                or mode == "chains" and i not in chained):
            continue
        parent, = node["args"]
        if fanout[parent] == 1 and nodes.get(parent, {}).get("op") != "sbuf":
            skipped.add(i)
            remaining[node["level"]] -= 1

    if not skipped:
        return g, []
    mapping = {i: i for i in g["inputs"]}
    result, edges = [], []
    for i, node in nodes.items():
        if i in skipped:
            continue
        new_id = mapping[i] = len(mapping)
        args, mask = [], []
        for j, (p, inv) in enumerate(zip(node["args"], node["invert"], strict=True)):
            if p in skipped:
                edges.append([new_id, j])
                inv ^= nodes[p]["invert"][0]
                p = nodes[p]["args"][0]
            args.append(mapping[p])
            mask.append(inv)
        result.append(dict(node, id=new_id, args=args, invert=mask))
    graph = dict(g, nodes=result, outputs=[mapping[i] for i in g["outputs"]], relay_edges=edges)
    emit.levels(graph)
    if signature(graph) != signature(g):
        raise ValueError("relay removal changed a computation or output polarity")
    return graph, sorted(skipped)
