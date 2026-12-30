"""Build the 2×2 keeper-parity tile and trim its clock distribution and relays."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.optimized import run
from surfing.tile.run import stimuli
from surfing.tree.tree import distribute


BUILD = run.BUILD.parent / "compact"


def drive(d, offset_ps):
    """Center held input changes offset_ps after the root, keeping the clock fixed."""
    source, text = d["source"], d["deck"]
    words, period = source["words"], source["period_ps"]
    roots = [source["rise_ps"] + k*period for k in range(len(words))]

    def sources(offset):
        times = [r + offset + period//5 for r in roots]
        lines = stimuli(range(len(d["groups"])), words, times, period, d["supply_v"])
        if any(not line.startswith("Vd") for line in lines[2:]):
            raise ValueError("expected only held input sources")
        return "\n".join(lines[2:])

    old = sources(-(period//5))
    if text.count(old) != 1:
        raise ValueError("unexpected original input timing")
    return dict(d, deck=text.replace(old, sources(offset_ps)), data_offset_ps=offset_ps)


def prune(d):
    """Replace empty subtrees by their input load, preserving every live wire."""
    text = d["deck"]
    for k, spine in enumerate(d["pins"]["spines"]):
        for j, (tap, level) in enumerate(zip(spine, d["pins"]["leaves"], strict=True)):
            n, remainder = divmod(len(level), len(d["pins"]["spines"]))
            if remainder:
                raise ValueError(f"unbalanced distribution at level {j}")
            args = tap, f"p{k}_{j}_", level[n*k:n*(k+1)], 64
            old, _ = distribute(*args, tx=j == 0)
            new, _ = distribute(*args, tx=j == 0, prune=True)
            if text.count(old) != 1:
                raise ValueError(f"missing tree at {tap}")
            text = text.replace(old, new)
    return dict(d, deck=text)


def relays(d):
    """Keep the logical buffer operation while substituting the shorter cell."""
    text = d["deck"]
    count = sum(n["op"] == "sbuf" for n in d["graph"]["nodes"])
    if text.count(" vdd sbuf\n") != count:
        raise ValueError("unexpected number of physical relays")
    text = text.replace(" vdd sbuf\n", " vdd psbuf\n")
    text = text.replace('.include "dual.spice"', '.include "dual.spice"\n.include "relay.spice"')
    return dict(d, deck=text, libs=[*d["libs"], "pseudo/relay.spice"])


def shorten(g, stages=2):
    """Let earlier sums enter storage up to `stages` levels ahead of the carry."""
    cells = {n["id"]: n for n in g["nodes"]}
    cut, outputs = set(), []
    for pin in g["outputs"]:
        while cells[pin]["op"] == "sbuf" and cells[pin]["level"] > g["depth"]-stages:
            cut.add(pin)
            pin, = cells[pin]["args"]
        outputs.append(pin)
    ids = {pin: pin for pin in g["inputs"]}
    nodes = []
    for n in g["nodes"]:
        if n["id"] not in cut:
            i = ids[n["id"]] = len(ids)
            nodes.append(dict(n, id=i, args=[ids[p] for p in n["args"]]))
    return dict(g, nodes=nodes, outputs=[ids[p] for p in outputs])


def circuit(kind, period, corner="tt", *, name="tile"):
    d = run.circuit(name, "fused", corner=corner, period=period,
                    taper=True, keeper=True, wn=1.15)
    if kind == "fused":
        return d
    if kind == "pruned":
        return prune(d)
    if kind == "pruned_psbuf":
        return relays(prune(d))
    if kind in ("cut2", "cut2_psbuf"):
        shorter = run.design(name, graph_obj=shorten(d["graph"]), corner=corner,
                             period=period, wn=d["wn"], spine_builder=run.tapered,
                             by_output=True, words=d["source"]["words"], energy=True)
        shorter["deck"] = shorter["deck"].replace('.include "parity.spice"',
                                                   '.include "keeper.spice"')
        shorter["libs"] = d["libs"]
        trimmed = prune(shorter)
        return trimmed if kind == "cut2" else relays(trimmed)
    raise ValueError(kind)
