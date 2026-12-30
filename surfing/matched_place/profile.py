"""Extract the reference phase residual at each logic sink from the passing TT burst."""

from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from surfing.tile.trace import edges, events, payload_sha256, read_raw
from surfing.wires.report import digest


HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[1]/"build/surfing"
BASE = BUILD/"compact_route/dot4_tight"
BURST = BUILD/"compact_rc/tight600_coupled"


def profile():
    evidence = HERE.parent/"compact_rc/evidence/tight600_coupled.json"
    stats = json.loads(evidence.read_text())
    raw = BURST/"trace.raw"
    if (stats["samples_sha256"] != payload_sha256(raw)
            or stats["annotation"]["graph_sha256"] != digest(BASE/"graph.json")):
        raise ValueError("expected the measured reference burst and its placement graph")
    graph = json.loads((BASE/"graph.json").read_text())
    t, values = read_raw(raw, stats["source"]["stop_ps"])
    tr = {k: edges(t, v, .5*stats["supply_v"]) for k, v in values.items()}
    dt = defaultdict(dict)
    weak = {}
    for k, (kind, ports) in graph["cells"].items():
        if "fast" not in ports:
            continue
        leaf = ports["fast"]
        f = tr["f"+k[2:]]
        weak[leaf] = min(weak.get(leaf, 2.), min(f["peak_v"]))
        level = leaf.split("_")[1]
        for pin in ("at", "bt", "ct"):
            if pin in ports:
                pair = [f"pin_{k}_{pin[0]}{rail}" for rail in ("t", "f")]
                data = events(pair, tr)
                shift = [rise-fast for (rise, _, _), fast in zip(data, f["rise_ps"], strict=True)]
                dt[level][k+":"+pin] = median(shift)
    center = {k: median(row.values()) for k, row in dt.items()}
    residual = {pin: round(v-center[level], 3) for level, row in dt.items() for pin, v in row.items()}
    return dict(sample_sha256=stats["samples_sha256"], placed_sha256=digest(BASE/"placed.def"),
                graph_sha256=digest(BASE/"graph.json"), min_leaf_v=weak,
                center_ps={k: round(v, 3) for k, v in center.items()}, residual_ps=residual)


if __name__ == "__main__":
    print(json.dumps(profile(), indent=2, sort_keys=True, allow_nan=False))
