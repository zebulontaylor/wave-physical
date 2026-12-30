"""Remeasure the routed dot circuits on carry training and fresh holdout inputs."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from surfing.compile import area, check, emit, fast
from surfing.compile.fast_search import candidate, metrics, save
from surfing.compile_energy.intervals import record
from surfing.compile_route import recovery, route
from surfing.compile_dot import fast_dot as dot


def circuit(kind, lower, plan):
    """Bind the routed circuit to the same arithmetic and FAST assignment as the placement study."""
    graph = dot.read(lower)
    base = dot.read(dot.GRAPH)
    if kind == "weak":
        if graph != base or plan is not None:
            raise ValueError("expected the fully timed Weak dot")
        return graph, {"weak": True}
    compact, removed = dot.compact(base)
    selection = fast.load(plan, graph)
    expected = candidate(compact, removed, "off", restore=(274, 275))
    if graph != compact or selection != expected.selection:
        raise ValueError("expected the repaired compact dot")
    return graph, {"selection": selection}


def audited_route(path, lower, graph, options, rows):
    """Recheck the original route with its own clock, independently of replay timing."""
    recovery.verify(path)
    planned = route.read(path)
    # The original route used the implicit 50% clock, even when replay changes duty.
    design = emit.design(graph, rows, period=720, **options)
    if (planned.graph["lower_sha256"] != sha256(lower.read_bytes()).hexdigest()
            or (path/"source.spice").read_text() != design["deck"]):
        raise ValueError("route used different lowering or training inputs")
    route.verify_audit(path, design, planned)
    audit = dot.read(path/"audit.json")
    inv = area.inventory(graph, **options)
    if (audit["counts"] != inv["counts"] or audit["cell_area_um2"] != inv["cell_area_um2"]
            or audit["physical_cells"] != inv["instances"]):
        raise ValueError("routed masters differ from the generated inventory")
    return audit, inv


def remeasure(design, folder, read_ps):
    """Require the saved metadata, device models and read policy to match the transient."""
    result = check.measure(design, folder, read_ps)
    if json.loads(json.dumps(result)) != dot.read(folder/"results.json"):
        raise ValueError(f"changed result in {folder}")
    meta = emit.metadata(design)
    meta.update(samples=result["samples"], samples_sha256=result["samples_sha256"])
    if json.loads(json.dumps(meta)) != dot.read(folder/"meta.json"):
        raise ValueError(f"changed metadata in {folder}")
    dot.validate(design, result, read_ps)
    if result["verdict"] == "pass":
        dot.require_pass(design, result)
    elif result["verdict"] != "fail" or not result["errors"]:
        raise ValueError(f"inconsistent verdict in {folder}")
    return result


def evidence(result):
    fields = ("verdict", "errors", "first", "q", "read_ps", "deck_sha256", "samples",
              "samples_sha256", "ngspice", "source")
    report = {key: result[key] for key in fields}
    report["launches"] = len(result["expected"])
    return report


def summarize(kind, lower, plan, path, training, fresh, period=720, high_ps=None):
    graph, options = circuit(kind, lower, plan)
    bursts = dot.stimuli()
    audit, inv = audited_route(path, lower, graph, options, bursts["carry"])
    core = audit["placed_core_area_um2"]
    report = {key: inv[key] for key in ("graph_sha256", "instances", "gates", "counts",
                                        "area_um2", "cell_area_um2")}
    high = period / 2 if high_ps is None else high_ps
    report.update(rows=audit["rows"], sites_per_row=audit["sites_per_row"],
                  high_ps=high, low_ps=period-high,
                  placed_core_area_um2=core, period_ps=period, annotation=audit["annotation"],
                  audit_sha256=sha256((path/"audit.json").read_bytes()).hexdigest())
    read_ps = None
    for role, rows, folder in (("training", bursts["carry"], training),
                               ("fresh", bursts["fresh"], fresh)):
        design = emit.layout(emit.design(graph, rows, period=period, high_ps=high_ps, **options), route=path)
        annotation = design["annotation"]
        if any(annotation[k] != v for k, v in audit["annotation"].items() if k != "ideal_deck_sha256"):
            raise ValueError("replay differs from the audited SPEF")
        result = remeasure(design, folder, read_ps)
        if result["cells"] != inv["counts"] or result["graph_sha256"] != inv["graph_sha256"]:
            raise ValueError("replay differs from the routed inventory")
        report[role] = evidence(result)
        report["verdict"] = result["verdict"]
        if result["verdict"] == "fail":
            return report
        if role == "training":
            # Match the compiler CLI format, including timestamps in failure diagnostics.
            read_ps = float(result["read_ps"])
            includes = result["includes_sha256"]
        elif result["includes_sha256"] != includes:
            raise ValueError("device models changed after training")
    energy = record(fresh)
    report["fresh"].update(metrics(result, inv, energy["occupied_pj"], core),
                           occupied_pj=energy["occupied_pj"], cycles_pj=energy["cycles_pj"],
                           occupied_start=energy["occupied_start"], minimum_ps=result["inputs_at_half_supply"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="run directory containing route_KIND and spef_KIND-*")
    parser.add_argument("--kind", choices=("weak", "repaired"), help="require one circuit instead of all completed runs")
    parser.add_argument("--period", type=int, default=720, help="replay period in ps")
    parser.add_argument("--high-ps", type=int, help="replay high width in ps (default half the period)")
    parser.add_argument("--out", type=Path, help="default WORK/routed.json")
    for name in ("route", "training", "fresh", "graph", "plan"):
        parser.add_argument("--"+name, type=Path, help="path override for a single --kind")
    args = parser.parse_args()
    if not args.kind and any((args.route, args.training, args.fresh, args.graph, args.plan)):
        parser.error("path overrides require --kind")
    work = args.work.resolve()
    results = {}
    for kind in ([args.kind] if args.kind else ["weak", "repaired"]):
        path = args.route or work/f"route_{kind}"
        training = args.training or work/f"spef_{kind}-training"
        fresh = args.fresh or work/f"spef_{kind}-fresh"
        if not args.kind:
            if not (training/"results.json").is_file():
                continue
            if dot.read(training/"results.json")["verdict"] == "pass" and not (fresh/"results.json").is_file():
                continue
        graph = args.graph or (dot.GRAPH if kind == "weak" else work/"rc_search/graph.json")
        plan = args.plan or (None if kind == "weak" else work/"rc_search/plan.json")
        results[kind] = summarize(kind, graph, plan, path, training, fresh, args.period, args.high_ps)
    if not results:
        parser.error("no completed routed bursts")
    out = args.out or work/"routed.json"
    save(out, results)
    print(out)
    return int(any(item["verdict"] == "fail" for item in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
