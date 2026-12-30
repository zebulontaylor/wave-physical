"""Recount padded and pruned distribution inverters for the two graphs."""

from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from surfing.area.estimate import footprints, pad_cost
from surfing.tree.tree import distribute


def inventory(graph, copies, prune=False):
    totals = Counter()
    pads = []
    for level, width in enumerate([graph["inputs"], *graph["levels"]]):
        for k in range(copies):
            first = width*k//copies
            last = width*(k+1)//copies
            pins = [f"f{i}" for i in range(first, last)]
            lines, metrics = distribute("tap", "p", pins, tx=level == 0, prune=prune)
            totals.update(metrics)
            pads.extend(float(line.split()[3][:-1]) for line in lines.splitlines()
                        if line.startswith("Cpad"))
    support = footprints(HERE.parent/"layout/support.lef", {"tree": "tree_inv"})
    gates = totals["inverters"]*support["tree"]["area_um2"]
    load_area = pad_cost(pads)["double_height_um2"]
    return {key: round(value, 6) for key, value in totals.items()} | {
        "pad_count": len(pads), "pad_um2": load_area, "inv_um2": round(gates, 6),
        "area_um2": round(gates+load_area, 6)
    }


def report():
    graphs = json.loads((ROOT.parent/"wave-array/surfing/results.json").read_text())["graphs"]
    return {name: {kind: inventory(graphs[name], copies, prune=kind == "pruned")
                   for kind in ("padded", "pruned")}
            for name, copies in (("dot4", 1), ("tile", 4))}


if __name__ == "__main__":
    print(json.dumps(report(), indent=2))
