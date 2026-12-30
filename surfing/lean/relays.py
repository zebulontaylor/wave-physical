"""Delay the three earliest receiver inputs in each dot with extra pulse gates."""

from collections import Counter

from surfing.compact import design


def restore(g):
    """Retain output levels for the other seven bits in each 10-bit dot."""
    if g["name"] != "tile" or len(g["outputs"]) != 40:
        raise ValueError("Expected four 10-bit dot products")
    nodes = list(g["nodes"])
    levels = {n["id"]: n["level"] for n in nodes}
    outputs = list(g["outputs"])
    for bit, pin in enumerate(g["outputs"]):
        if bit % 10 < 3:
            if levels[pin] != 9:
                raise ValueError("Expected the three earliest outputs at level 9")
            for stage in ([10,11] if bit % 10 == 0 else [10]):
                pin = outputs[bit]
                outputs[bit] = len(g["inputs"])+len(nodes)
                nodes.append(dict(id=outputs[bit], op="sbuf", args=[pin], level=stage))

    ids = {pin:pin for pin in g["inputs"]}
    ordered = []
    levels = [0]*len(ids)
    for n in sorted(nodes, key=lambda row:row["level"]):
        args = [ids[x] for x in n["args"]]
        if any(levels[x]+1 != n["level"] for x in args):
            raise ValueError("A data edge skips a timing stage")
        pin = ids[n["id"]] = len(ids)
        ordered.append(dict(n, id=pin, args=args))
        levels.append(n["level"])
    result = dict(g, nodes=ordered, outputs=[ids[x] for x in outputs])
    loads = Counter(x for n in ordered for x in n["args"])
    loads.update(result["outputs"])
    if any(loads[i] not in (1,2) for i in range(len(levels))):
        raise ValueError("Unexpected load on an arithmetic or transmitter rail")
    if design.shorten(result) != g:
        raise ValueError("Removing the 16 terminal identities did not recover cut2")
    return result


def circuit(period, corner):
    d = design.circuit("cut2", period, corner)
    g = restore(d["graph"])
    run = design.run
    deck = run.design("tile", graph_obj=g, corner=corner, period=period, wn=d["wn"],
                      spine_builder=run.tapered, by_output=True,
                      words=d["source"]["words"], energy=True)
    deck["deck"] = deck["deck"].replace('.include "parity.spice"', '.include "keeper.spice"')
    deck["libs"] = d["libs"]
    return design.prune(deck)
