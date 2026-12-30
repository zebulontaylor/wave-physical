"""Compare extracted wires from two routes of the same placed pulse graph."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from surfing.compile_route import execute, guides
from surfing.extracted.network import verify_route
from surfing.wires.report import digest, distribution


def summary(rc, rows, peers):
    """Count each loaded net once. A coupling capacitor loads both endpoints."""
    if rows.keys() != rc.keys():
        raise ValueError("missing extracted signal net")
    families = {}
    for kind in sorted({r["class"] for r in rows.values()}):
        nets = [n for n in rows if rows[n]["class"] == kind]
        families[kind] = dict(
            cap_ff=distribution([rc[n]["cap_ff"] for n in nets]),
            max_res_ohm=distribution([rc[n]["max_res_ohm"] for n in nets]),
            heaviest=max(nets, key=lambda n:(rc[n]["cap_ff"], n)))
    differences = [abs(rc[a]["cap_ff"]-rc[b]["cap_ff"]) for a,b in peers.items()
                   if a < b and a in rc and b in rc]
    return dict(families=families, imbalance_ff=distribution(differences) if differences else None,
                wire_end_total_ff=round(sum(v["cap_ff"] for v in rc.values()), 6))


def results(path):
    report = json.loads((path/"results.json").read_text())
    audit = json.loads((path/"audit.json").read_text())
    if (not report["routed"] or report["router_violations"] or
            audit["results_sha256"] != digest(path/"results.json")):
        raise ValueError("incomplete route or mismatched audit")
    for name, expected in report["sha256"].items():
        if digest(path/name) != expected:
            raise ValueError(f"changed {name}")
    if (path/"execution.json").is_file():
        execute.verify(path)
    text = (path/"source.spice").read_text()
    graph = json.loads((path/"graph.json").read_text())
    if graph.get("topology") == "compiled_registered":
        from surfing.compile_io import bench
        from surfing.readout import registered
        devices = {line.split()[0].lower():line for line in text.splitlines()}
        names, _ = registered.terminals(graph, devices)
        _, annotation = bench.extracted(path, graph, names, devices)
        if annotation != audit["annotation"]:
            raise ValueError("registered SPEF annotation differs")
    else:
        verify_route(path, text)
    return report, json.loads((path/"rc.json").read_text())


def forecast(path):
    """Recompute proposals from existing global routes without modifying the originals."""
    with TemporaryDirectory() as tmp:
        for filename in guides.FILES:
            shutil.copyfile(path/filename, Path(tmp)/filename)
        plan = guides.run(Path(tmp))
    changes = plan["changed"]
    return dict(input_sha256=plan["sha256"], nets=plan["nets"], examined=len(plan["examined"]),
                skipped=plan["skipped"], edited=sorted(changes),
                families=dict(sorted(Counter(v["family"] for v in changes.values()).items())),
                saved_steps=sum(v["before"]["steps"]-v["after"]["steps"] for v in changes.values()),
                predicted_saved_ff=round(sum(v["before"]["cap_ff"]-v["after"]["cap_ff"]
                                             for v in changes.values()), 6))


def screen(control, guided):
    """Prefer the trial only for a strict Pareto improvement in extracted costs."""
    def costs(view):
        result = {key:view[key] for key in ("wire_um", "wire_end_total_ff")}
        if view["imbalance_ff"]:
            result["imbalance_ff"] = view["imbalance_ff"]["maximum"]
        for kind, stats in view["families"].items():
            for key in ("cap_ff", "max_res_ohm"):
                result[f"{kind}.{key}"] = stats[key]["maximum"]
        return result

    base, trial = costs(control), costs(guided)
    if base.keys() != trial.keys():
        raise ValueError("extracted costs have different net families")
    improved = sorted(key for key in base if trial[key] < base[key])
    worse = sorted(key for key in base if trial[key] > base[key])
    return dict(preferred="guided" if improved and not worse else "control",
                improved=improved, worse=worse)


def impact(rows, peers, before, after, changes):
    """Separate intended edits from induced routing changes across all nets."""
    cap = {n:round(after[n]["cap_ff"]-before[n]["cap_ff"], 6) for n in rows}
    other = sorted(rows.keys()-changes.keys(), key=lambda n:(-cap[n],n))
    neighbours = [dict(net=n, family=rows[n]["class"], delta_ff=cap[n],
                       extracted=[before[n], after[n]]) for n in other if cap[n] > 0]
    pair_delta = {}
    for a, b in peers.items():
        if a < b and a in rows and b in rows:
            delta = [round(abs(sample[a]["cap_ff"]-sample[b]["cap_ff"]), 6)
                     for sample in (before,after)]
            pair_delta[a] = dict(nets=[a,b], imbalance_ff=delta, increase_ff=round(delta[1]-delta[0],6),
                                 edited=(a in changes or b in changes))
    worst = sorted(pair_delta.values(), key=lambda row:(-row["increase_ff"], row["nets"]))
    return dict(predicted_delta_ff=round(sum(r["after"]["cap_ff"]-r["before"]["cap_ff"]
                                              for r in changes.values()),6),
                edited_delta_ff=round(sum(cap[n] for n in changes),6),
                unedited_delta_ff=round(sum(cap[n] for n in other),6),
                unedited_cap_increases=len(neighbours), largest_unedited_increases=neighbours[:5],
                largest_pair_increases=[row for row in worst[:5] if row["increase_ff"] > 0],
                edited_pairs=[row for row in worst if row["edited"]])


def compare(base, trial):
    files = ("source.spice", "graph.json", "cells.lef", "placed.def", "route.guide",
             "floorplan.tcl", "placement.tcl", "routing_reserve")
    shared = {n:digest(base/n) for n in files}
    for name, value in shared.items():
        if digest(trial/name) != value:
            raise ValueError(f"unmatched control {name}")
    if (base/"repaired.guide").exists():
        raise ValueError("control already includes repairs")
    graph = json.loads((base/"graph.json").read_text())
    mixed = graph.get("topology") == "compiled_registered"
    feedback_mode = (trial/"guide_control.json").exists()
    if feedback_mode:
        from surfing.compile_route import feedback
        checks = feedback.verify(trial)
    elif mixed:
        from surfing.compile_route import mixed_guides
        checks = mixed_guides.verify(trial)
    else:
        checks = guides.verify(trial)
    rows, peers = guides.classes(graph)
    if mixed:
        for row in rows.values():
            if row["class"] == "leaf" and all(pin.endswith(":in") for pin in row["sinks"]):
                row["class"] = "branch"
    report = dict(design=graph["design"], common_sha256=shared, examined=len(checks["examined"]),
                  skipped=checks["skipped"], policy_sha256=checks["sha256"]["guides.py"])
    before, after = results(base), results(trial)
    if feedback_mode:
        snapshot = json.loads((trial/"guide_control.json").read_text())
        if (snapshot["rc_sha256"] != before[0]["sha256"]["rc.json"] or
                snapshot["spef_sha256"] != before[0]["sha256"]["routed.spef"] or
                snapshot["cap_ff"] != {n:v["cap_ff"] for n,v in before[1].items()}):
            raise ValueError("feedback used a different extracted control")
    if feedback_mode or mixed:
        # Two identical routings can have different SPEF timestamps.
        def wire_body(folder):
            signature = sha256()
            with (folder/"routed.spef").open("rb") as stream:
                for line in stream:
                    if not line.startswith(b"*DATE "):
                        signature.update(line)
            return signature.digest()

        policy = "mixed_guides.py" if mixed else "feedback.py"
        report.update(policy_sha256=checks["sha256"][policy], groups=checks["groups"],
                      group_budget=checks["group_budget"],
                      same_routed_def=digest(base/"routed.def") == digest(trial/"routed.def"),
                      same_spef_ignoring_date=wire_body(base) == wire_body(trial),
                      impact=impact(rows, peers, before[1], after[1], checks["changed"]))
    for label, (record, rc) in (("control",before), ("guided",after)):
        report[label] = dict(router_violations=record["router_violations"],
                             wire_um=round(sum(record["wire_length_um"].values()),2),
                             rc_sha256=record["sha256"]["rc.json"],
                             spef_sha256=record["sha256"]["routed.spef"], **summary(rc,rows,peers))
    if before[0]["openroad"] != after[0]["openroad"]:
        raise ValueError("different OpenROAD versions")
    report["openroad"] = before[0]["openroad"]
    edits = checks["changed"]
    report["edited"] = {n:dict(prediction=row, extracted=[before[1][n],after[1][n]])
                        for n,row in edits.items()}
    report["nets"] = len(rows)
    report["changed_rc_by_family"] = dict(sorted(Counter(
        rows[n]["class"] for n in rows if before[1][n] != after[1][n]).items()))
    report["changed_without_guide_edit"] = sum(
        before[1][n] != after[1][n] for n in rows if n not in edits)
    # Detailed routing can change the dominant load on an unedited neighbour.
    witnesses = {stats["heaviest"] for side in ("control", "guided")
                 for stats in report[side]["families"].values()}
    report["peak_loads"] = {
        n:dict(family=rows[n]["class"], edited=n in edits, extracted=[before[1][n], after[1][n]])
        for n in sorted(witnesses)}
    report["screen"] = screen(report["control"], report["guided"])
    return report


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("trial", type=Path, nargs="?")
    parser.add_argument("--forecast", action="store_true", help="estimate guide changes in base")
    args = parser.parse_args()
    if args.forecast != (args.trial is None):
        parser.error("use BASE TRIAL for a comparison, or BASE --forecast for a dry run")
    result = forecast(args.base) if args.forecast else compare(args.base, args.trial)
    print(json.dumps(result, indent=2, allow_nan=False))
