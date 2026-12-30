"""Offline error analysis against completed OpenRCX reports."""

from hashlib import sha256
import json
from math import ceil, fsum, isfinite
from pathlib import Path

from surfing.compact_rc.loads import nominal


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def errors(predicted, actual):
    """Signed error is predicted minus extracted, in the original units."""
    if not actual or predicted.keys() != actual.keys():
        raise ValueError("comparison requires identical nonempty signal inventories")
    keys = sorted(actual)
    diff = {n:predicted[n]-actual[n] for n in keys}
    if not all(map(isfinite, diff.values())):
        raise ValueError("nonfinite RC")
    worst = max(keys, key=lambda n:abs(diff[n]))
    values = sorted(abs(x) for x in diff.values())
    return dict(count=len(keys), mae=round(fsum(values)/len(keys), 6),
                bias=round(fsum(diff.values())/len(keys), 6),
                p95=round(values[ceil(.95*len(keys))-1], 6),
                worst=dict(pin=worst, predicted=round(predicted[worst], 6),
                           extracted=round(actual[worst], 6), delta=round(diff[worst], 6)))


def hit_rate(rows, actual, key, k=20):
    """How many of the highest-coupling nets would the screen flag?"""
    select = lambda data, label: sorted(data, key=lambda n:(-data[n][label], n))[:k]
    top = select(actual, key)
    return dict(count=len(top), overlap=len(set(top).intersection(select(rows, key))),
                by_wire_cap=len(set(top).intersection(select(rows, "cap_ff"))))


def compare(folder, prediction):
    """Call only after prediction. Use the exact same placement and graph."""
    folder = Path(folder)
    actual = json.loads((folder/"rc.json").read_text())
    paths = json.loads((folder/"sink_r.json").read_text())
    graph = json.loads((folder/"graph.json").read_text())
    base, _, _ = nominal((folder/"source.spice").read_text(), graph)
    rows = prediction["rc"]
    if rows.keys() != actual.keys() or prediction["sink_r"].keys() != paths.keys():
        raise ValueError("measured wire or sink set differs from predicted")
    def values(block, k):
        return {n:r[k] for n,r in block.items()}
    result = {key:errors(values(rows, key), values(actual, key))
              for key in ("cap_ff", "ground_ff", "coupling_ff", "max_res_ohm")}
    result["sink_r_ohm"] = errors(prediction["sink_r"], paths)
    result["nominal_ff"] = errors({n:base.get(n, 0.) for n in rows}, values(actual, "cap_ff"))
    result["coupling_tail"] = hit_rate(rows, actual, "coupling_ff")
    result["sha256"] = {p:digest(folder/p) for p in ("rc.json", "sink_r.json")}
    return result
