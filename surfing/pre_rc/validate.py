"""Evaluate frozen predictions against the RC summaries of complete routes."""

from argparse import ArgumentParser
from bisect import bisect_left
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.loads import nominal
from surfing.pre_rc import estimate, guide
from surfing.wires.report import digest

BUILD = estimate.HERE.parents[1] / "build/surfing/compact_route"
TRIALS = ["dot4_tight", "cut2_tx2", "cut2_guide", "cut2_short", "dot4_auto"]
MODELS = ["legacy", "raw", "placed", "raw_guide", "guided"]
BINS = {"cap_ff": [1, 2, 5, 10, 20], "path_ohm": [2, 5, 10, 20, 50]}


def observed(folder, prediction):
    """Check coverage, units and the matched extraction before comparing errors."""
    rc, sink = (json.loads((folder/name).read_text()) for name in ("rc.json", "sink_r.json"))
    if rc.keys() != prediction["rc"].keys() or sink.keys() != prediction["sink_r"].keys():
        raise ValueError(f"extraction coverage mismatch on {folder.name}")
    for net, row in rc.items():
        pins = prediction["rc"][net]["sinks"]
        if (not math.isclose(row["cap_ff"], row["ground_ff"]+row["coupling_ff"],
                             rel_tol=.0001, abs_tol=1e-5)
                or row["max_res_ohm"] != max(sink[k] for k in pins)
                or row["cap_ff"] <= 0):
            raise ValueError(f"invalid extracted RC for {net}")
    if any(not math.isfinite(v) or v < 0 for v in sink.values()):
        raise ValueError("invalid extracted resistance")
    return rc, sink


def metrics(keys, truth, estimates, bins=None):
    """Each net or pin gets one vote. Include empty bins and use nearest rank."""
    keys = sorted(keys)
    absolute = [[abs(v[k]-truth[k]) for k in keys] for v in estimates]
    result = dict(n=len(keys), extracted_mean=round(mean(truth[k] for k in keys), 4),
                  mean=[round(mean(v[k] for k in keys), 4) for v in estimates],
                  mae=[round(mean(e), 4) for e in absolute])
    if bins:
        hist = [Counter(bisect_left(bins, e) for e in values) for values in absolute]
        result["absolute_error_histogram"] = [[h[i] for i in range(len(bins)+1)] for h in hist]
        result["p95_absolute_error"] = [round(sorted(e)[math.ceil(.95*len(e))-1], 4)
                                        for e in absolute]
    worst = {}
    for name in ("placed", "guided"):
        i = MODELS.index(name)
        key = keys[absolute[i].index(max(absolute[i]))]
        worst[name] = [key, round(estimates[i][key], 4), round(truth[key], 4)]
    result["worst"] = worst
    return result


def trial(folder, guide_name="route.guide", watch=()):
    graph = json.loads((folder/"graph.json").read_text())
    wires, _, paths = nominal((folder/"source.spice").read_text(), graph)
    raw = estimate.predict(folder, model=None)
    placed = estimate.predict(folder)
    raw_guide = guide.predict(folder, model=None, guide=guide_name)
    guided = guide.predict(folder, guide=guide_name)
    rc, sink = observed(folder, placed)
    cap = {n:r["cap_ff"] for n,r in rc.items()}
    caps = [{n:wires[n] for n in cap}]
    resistances = [{p:paths.get(p, 0.) for p in sink}]
    classes = defaultdict(list)
    for n, row in placed["rc"].items():
        classes[row["class"]].append(n)
    for model in (raw, placed, raw_guide, guided):
        if model["rc"].keys() != rc.keys() or model["sink_r"].keys() != sink.keys():
            raise ValueError("model coverage mismatch")
        caps.append({n:r["cap_ff"] for n,r in model["rc"].items()})
        resistances.append(model["sink_r"])

    def summary(nets, all_nets=False):
        pins = [p for n in nets for p in placed["rc"][n]["sinks"]]
        return dict(cap_ff=metrics(nets, cap, caps, BINS["cap_ff"] if all_nets else None),
                    path_ohm=metrics(pins, sink, resistances, BINS["path_ohm"] if all_nets else None))

    inputs = ["graph.json", "source.spice", "placed.def", "cells.lef", guide_name]
    hashes = {f:digest(folder/f) for f in [*inputs, "rc.json", "sink_r.json"]}
    route = json.loads((folder/"results.json").read_text())
    if (not route["routed"] or route["router_violations"] or
            any(hashes[f] != route["sha256"][f] for f in hashes if f in route["sha256"])):
        raise ValueError(f"route not clean or files changed in {folder}")
    rows = dict(sha256=hashes, all=summary(rc, True),
                classes={label:summary(nets) for label,nets in sorted(classes.items())})
    rows["total_ff"] = dict(estimated=[round(sum(c.values()), 4) for c in caps],
                            extracted=round(sum(cap.values()), 4),
                            ground=round(sum(v["ground_ff"] for v in rc.values()), 4),
                            coupling_both_ends=round(sum(v["coupling_ff"] for v in rc.values()), 4))
    data = sorted(classes["transmitter"]+classes["logic"])
    worst = sorted(data, key=cap.get, reverse=True)[:10]
    rows["top10_data"] = dict(extracted=worst, hits=[
        len(set(worst).intersection(sorted(data, key=c.get, reverse=True)[:10])) for c in caps])
    for net in watch:
        if net not in rc:
            continue
        a, b = placed["rc"][net], guided["rc"][net]
        rows.setdefault("examples", {})[net] = dict(
            placed_um=round(a["length_um"], 4), guide_steps=b["guide_steps"],
            guided_um=round(b["length_um"], 4),
            placed_ff=round(a["cap_ff"], 4), guided_ff=round(b["cap_ff"], 4),
            placed_ohm=round(a["max_res_ohm"], 4), guided_ohm=round(b["max_res_ohm"], 4),
            extracted=rc[net])
    return rows


def report(root):
    return dict(models=MODELS, histogram_upper_inclusive=BINS, calibration="dot4_inset",
                coefficients_sha256={p.name:digest(p) for p in (estimate.DEFAULT, guide.DEFAULT)},
                calibration_sha256={name:digest(root/"dot4_inset"/name) for name in
                                    ("placed.def","cells.lef","graph.json","route.guide",
                                     "rc.json","sink_r.json")},
                holdout={name:trial(root/name,
                                    "imported.guide" if name == "cut2_guide" else "route.guide",
                                    ("n332","n574","n816","n1058","n180") if name in
                                    ("cut2_tx2","cut2_guide") else ()) for name in TRIALS})


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=BUILD)
    args = parser.parse_args()
    print(json.dumps(report(args.root), allow_nan=False, separators=(",", ":")))
