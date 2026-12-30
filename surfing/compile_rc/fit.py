"""Recover the frozen coupling-share fit from one independent reference route."""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
import json
from math import fsum, log1p
from pathlib import Path

from surfing.grouping.group import Placement
from .model import Scorer
from .report import guided, parse
from .risk import family, sharing


def fit(layout, actual, boxes=None):
    rows = Scorer(layout).rows()
    if rows.keys() != actual.keys():
        raise ValueError("wire inventory differs from fit route")
    pitch = guided(layout, rows, boxes) if boxes is not None else 6900
    sharing(layout, rows, boxes, pitch)
    groups = defaultdict(list)
    for n, row in rows.items():
        cap = actual[n]["cap_ff"]
        ratio = actual[n]["coupling_ff"]/cap
        groups[family(row["class"])].append((log1p(row["parallel_demand"]), ratio, cap))
    model = {}
    for key, samples in sorted(groups.items()):
        weight = fsum(w for x,y,w in samples)
        x0 = fsum(x*w for x,y,w in samples)/weight
        y0 = fsum(y*w for x,y,w in samples)/weight
        norm = fsum((x-x0)**2*w for x,y,w in samples)
        slope = fsum((x-x0)*(y-y0)*w for x,y,w in samples)/norm if norm else 0.
        model[key] = [round(y0-slope*x0, 9), round(slope, 9)]
    return model


def report(folder):
    layout = Placement(folder)
    actual = json.loads((folder/"rc.json").read_text())
    boxes = parse((folder/"route.guide").read_text())
    return dict(reference=folder.name, placement=fit(layout, actual), guide=fit(layout, actual, boxes),
                sha256={f:sha256((folder/f).read_bytes()).hexdigest() for f in
                        ("cells.lef", "graph.json", "placed.def", "route.guide", "rc.json")})


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(report(parser.parse_args().folder), indent=2, allow_nan=False))
