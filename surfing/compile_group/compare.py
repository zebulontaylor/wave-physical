"""Compare planned loads and old-route pulse arrival differences without routing."""

from argparse import ArgumentParser
from collections import defaultdict
import json
from math import ceil
from pathlib import Path
from statistics import median

from surfing.tile import trace
from surfing.wires.report import digest
from .search import bank, inventory


def read(path):
    return json.loads(path.read_bytes())


def timing(events, groups, targets, count, step):
    """For each moved pin, compare it with every old sink of the receiving leaf."""
    differences, spans, buckets = [], [], defaultdict(list)
    if any(len(events[a]["rise_ps"]) != count or len(events[a]["fall_ps"]) != count for a in targets):
        raise ValueError("pulse train is incomplete")
    for old, pins in groups.items():
        for a in pins:
            new = targets[a]
            if new == old:
                continue
            kind = "cross_spine" if bank(new, False) != bank(old, False) else "same_spine"
            changes = []
            for j, edge in enumerate(events[a]["rise_ps"]):
                deltas = [events[b]["rise_ps"][j] - edge for b in groups[new]]
                differences.extend(deltas)
                changes.extend(deltas)
                buckets[kind].append(abs(median(deltas)))
            spans.append(max(changes) - min(changes))
    summary = {}
    for kind, values in sorted(buckets.items()):
        summary[kind] = dict(moved_pins=len(values)//count,
                             p95_abs_median_delta_ps=round(sorted(values)[ceil(.95*len(values))-1], 3),
                             peak_abs_median_delta_ps=round(max(values), 3))
    if spans:
        summary.update(min_delta_ps=round(min(differences), 3), max_delta_ps=round(max(differences), 3),
                       worst_pin_span_ps=round(max(spans), 3), two_steps_ps=2*step)
    return summary


def compare(control, trials, transient=None):
    graph = read(control/"graph.json")
    groups, pins = inventory(graph)
    spef = digest(control/"routed.spef")
    summary = dict(design=graph["design"], spef_sha256=spef, assignments=[])
    if transient:
        results = read(transient/"results.json")
        annotation = results["annotation"]
        raw = transient/"trace.raw"
        if (annotation["spef_sha256"] != spef or annotation["graph_sha256"] != digest(control/"graph.json")
                or trace.payload_sha256(raw) != results["samples_sha256"]
                or digest(transient/"run.sp") != results["deck_sha256"]):
            raise ValueError("measurements differ from the control")
        source = results["source"]
        times, volts = trace.read_raw(raw, source["stop_ps"])
        roots = [source["rise_ps"] + j*source["period_ps"] for j in range(len(source["words"]))]
        threshold = results["supply_v"]/2
        if len(times) != results["samples"] or trace.rising(trace.edges(times, volts["clk"], threshold)) != roots:
            raise ValueError("sample count or launch edges differ")
        events = {k: trace.edges(times, volts[k], threshold) for k in pins}
        summary.update(samples_sha256=results["samples_sha256"], launches=len(roots),
                       period_ps=source["period_ps"], step_ps=results["step_ps"])
    for path in trials:
        plan = read(path/"regroup.json")
        proposed = read(path/"graph.json")
        targets = plan["assignment"]
        if (plan["control"]["spef_sha256"] != spef or targets.keys() != pins.keys()
                or any(proposed["branches"][a] != [targets[a], p] for a, p in pins.items())
                or digest(control/"placement.tcl") != digest(path/"placement.tcl")):
            raise ValueError("unmatched pulse assignment")
        item = {k:plan[k] for k in ("cross_spines", "changed_pins", "changed_spines", "before", "after")}
        item.update(plan_sha256=digest(path/"regroup.json"), graph_sha256=digest(path/"graph.json"))
        worst = max(plan["leaves"], key=lambda n: plan["leaves"][n]["control"]["cap_ff"])
        item["heaviest_control_leaf"] = dict(name=worst, **plan["leaves"][worst])
        if transient:
            item["control_rise_differences"] = timing(events, groups, targets, len(roots), results["step_ps"])
        summary["assignments"].append(item)
    return summary


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("plans", type=Path, nargs="+")
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.control, args.plans, args.trace), indent=2, allow_nan=False))
