"""Fit a simple wire-only adjustment from completed, independent SPEF extractions."""

from argparse import ArgumentParser
from collections import Counter
import json
from math import fsum
from pathlib import Path

from surfing.compile_route.ripup import PathTree
from surfing.compile_route.guides import grid
from surfing.wires.report import digest, extract


def fit(paths):
    rows, sources = [], []
    for path in paths:
        file = "imported.guide" if (path/"imported.guide").exists() else "route.guide"
        names = ["graph.json","placed.def",file,"routed.spef","rc.json"]
        graph = json.loads((path/"graph.json").read_text())
        routes = grid.parse((path/file).read_text())
        loaded, _ = extract((path/"routed.spef").read_text(),graph["nets"])
        if routes.keys() != loaded.keys() or loaded != json.loads((path/"rc.json").read_text()):
            raise ValueError("mismatched measured and guided nets")
        pitch = Counter(min(c-a,d-b) for boxes in routes.values()
                        for a,b,c,d,_ in boxes).most_common(1)[0][0]
        die = grid.die_size(path)
        for name,item in sorted(loaded.items()):
            if any(pin in graph["ports"] for pin in graph["nets"][name]):
                continue
            tree = PathTree.make(*grid.expand(routes[name],pitch,die),pitch)
            rows.append(([1.,tree.cap_ff,tree.via_count,len(graph["nets"][name])-2],item["cap_ff"]))
        sources.append({f:digest(path/f) for f in names})
    # Nonnegative coordinate descent keeps added length and vias monotone.
    coeff = [0.,1.,0.,0.]
    for _ in range(100):
        for j in range(4):
            denom = fsum(x[j]**2 for x,_ in rows)
            if denom:
                coeff[j] = max(0., coeff[j]+fsum(x[j]*(y-fsum(a*b for a,b in zip(coeff,x)))
                                                for x,y in rows)/denom)
    return dict(nets=len(rows), sources=sources, terms=["net","raw_ff","vias","additional_sinks"],
                weights=[round(c,8) for c in coeff])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("paths",nargs="+",type=Path)
    print(json.dumps(fit(parser.parse_args().paths),indent=2,allow_nan=False))
