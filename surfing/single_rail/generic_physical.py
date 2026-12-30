"""Route proved kernels and use extracted timing to choose the next edit.

Each OpenROAD invocation consumes one attempt. Keep the original shortlist,
failed layouts and accepted layouts in separate directories. Only a clean
route with complete SPEF annotation and a feasible schedule can rank.
"""

from collections import defaultdict, deque
from copy import deepcopy
import json
from math import isclose
from pathlib import Path
import shutil

from ..wires.report import digest
from . import closure, generic_cost, generic_proof, generic_schedule, map as mapper, route
from .generic import score


TARGET_UTILIZATION = 0.47826086956521746
FALLBACK_UTILIZATION = 0.38


def _check_proof(folder, rtl, interface, liberty):
    """Bind the proof to this source, interface and netlist before routing."""
    design = closure._read(folder / "design.json")
    proof = closure._read(folder / "proof.json")
    local = closure._read(folder / "interface.json")
    if (any(local[key] != interface[key] for key in ("top", "ports", "inputs", "outputs")) or
            any(design.get(key, []) != local.get(key, [])
                for key in ("inputs", "outputs", "unused_inputs"))):
        raise ValueError("Candidate interface differs from the requested kernel")
    if proof["rtl_sha256"] != {str(path): digest(path) for path in rtl}:
        raise ValueError("Candidate proof used different RTL")
    for name, expected in proof["sha256"].items():
        path = liberty if name == mapper.TT else folder / name
        if digest(path) != expected:
            raise ValueError(f"Changed proof input {name}")
    if (proof["sha256"]["mapped.v"] != design["sha256"]["mapped.v"] or
            design["sha256"][mapper.TT] != digest(liberty)):
        raise ValueError("Candidate mapping or library differs from the proof")
    return design


def _stage(folder, source, edit, rtl, interface, liberty):
    """Reprove an edited netlist before it can spend a route attempt."""
    if edit is None:
        shutil.copytree(source, folder, ignore=shutil.ignore_patterns(
            "route", "physical.json", "schedule.json", "wave_*.json", "router.log"))
    else:
        folder.mkdir()
        for name in ("interface.json", "small.lib", "arithmetic.json", "rtl.json", "logic.json"):
            if (source / name).is_file():
                shutil.copyfile(source / name, folder / name)
        design = deepcopy(edit)
        generic_proof.emit(folder, design)
        design["sha256"] = closure._read(source / "design.json")["sha256"]
        design["sha256"]["mapped.v"] = digest(folder / "mapped.v")
        # Preserve pin order so the netlist can be reconstructed byte for byte.
        (folder / "design.json").write_text(json.dumps(design, indent=2) + "\n")
        lowering = closure._read(source / "proof.json")["lowering"]
        local = closure._read(folder / "interface.json")
        generic_proof.prove(folder, design, rtl, local, liberty, lowering=lowering)
    return _check_proof(folder, rtl, interface, liberty)


def _plans(folder, design, liberty):
    """Weight near-critical relay checks and reserve tracks on their nets."""
    bounds = generic_schedule.estimate(folder, liberty=liberty)
    schedule = generic_schedule.choose(bounds)
    closure._plans(folder, True, True, schedule)
    place = closure._read(folder / "wave_place.json")
    place["eval_width_ps"] = schedule["eval_width_ps"]
    route.write_json(folder / "wave_place.json", place)
    # Limit spacing to a few branches per bank so it cannot dominate routing.
    spacing = closure._read(folder / "wave_route.json")
    banks = len(design["phases"])
    spacing.update(pulse_pairs=banks, data_nets=2 * banks)
    route.write_json(folder / "wave_route.json", spacing)


def _rescore(folder, design, liberty, platform, weights):
    """Replay the pin and RC audits, then time the routed netlist at TT."""
    summary = closure._audit(folder, platform)
    routed = folder / "route"
    if digest(routed / "interface.json") != digest(folder / "interface.json"):
        raise ValueError("Routed interface differs from the proved interface")
    rc = closure._read(routed / "rc.json")
    bounds = generic_schedule.estimate(folder, liberty=liberty, spef=routed / "design.spef")
    schedule = generic_schedule.choose(bounds)
    if any(slack < 0 for bank in schedule["stages"] for row in bank["relays"]
           for slack in row["slack_ps"].values()):
        raise ValueError("Negative routed pulse margin")
    cost = generic_cost.estimate(design, liberty=liberty, rc=rc, bounds=bounds)
    if (not cost["feasible"] or cost["static_period_ps"] != schedule["min_period_ps"] or
            not isclose(cost["area_um2"], summary["cell_area_um2"], rel_tol=1e-6)):
        raise ValueError("Estimated period or area differs from the audited route")
    route.write_json(folder / "schedule.json", schedule)
    report = dict(cost=cost, score=score(cost, weights), schedule=schedule,
                  route_sha256=summary["sha256"], schedule_sha256=digest(folder / "schedule.json"),
                  core_area_um2=summary["core_area_um2"])
    return report, bounds, rc


def _connections(design):
    """Identify unchanged wires by their physical pins, including cell sizes."""
    pins = defaultdict(set)
    for cell in design["cells"]:
        for pin, net in cell["pins"].items():
            pins[net].add((cell["name"], cell["type"], pin))
    return pins


def _proposals(source, design, liberty, bounds, rc, weights, report):
    """Compare edits to the same parent model before spending a route."""
    from . import generic_balance, generic_structural, generic_tree

    parent = generic_cost.estimate(design, liberty=liberty, rc=rc)
    baseline = score(parent, weights)
    connections = _connections(design)
    edits = []
    for generator, timing in ((generic_balance, dict(bounds=bounds, rc=rc)),
                              (generic_tree, dict(bounds=bounds, rc=rc)),
                              (generic_structural, dict(rc=rc))):
        for label, child in generator.variants(design, liberty=liberty, limit=8, **timing):
            pins = _connections(child)
            shared = {net: value for net, value in rc.items()
                      if net in pins and pins[net] == connections[net]}
            try:
                estimate = generic_cost.estimate(child, liberty=liberty, rc=shared, partial_rc=True)
                predicted = score(estimate, weights)
            except closure.REJECTIONS as error:
                report["rejected"].append(dict(source=str(source), edit=label, error=str(error)))
                continue
            report["proposed"].append(dict(source=str(source), edit=label, estimated_score=predicted,
                                           parent_estimate=baseline, reused_nets=len(shared)))
            if predicted < baseline:
                edits.append((predicted, label, child))
    return sorted(edits, key=lambda item: item[:2])


def run(out, candidates, *, routes, rtl, interface, liberty, weights=(2., 1., 1.), feedback=True):
    """Rank routed candidates by the compiler's weighted period, area and energy.

    A rejected wave layout gets one plain-route retry. If the best layout
    admits an improvement, use its extracted timing to propose the next
    mapping. Keep the parent until its child passes and wins on fresh RC.
    """
    out, liberty = Path(out).resolve(), Path(liberty).resolve()
    rtl = [Path(path).resolve() for path in rtl]
    if type(routes) is not int or routes < 0 or liberty.name != mapper.TT:
        raise ValueError("Expected a nonnegative route budget and SKY130 HD TT Liberty")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(f"Expected an empty directory at {out}")
    platform = {name: digest(liberty.parent / name) for name in route.PLATFORM}
    queue = deque((Path(path).resolve(), None, None, True) for path in candidates)
    report = dict(ranked=[], variants=[], rejected=[], proposed=[], routes_used=0,
                  route_budget=routes, weights=list(weights), feedback=feedback)
    seen = set()
    attempt = 0
    while queue and report["routes_used"] < routes:
        source, label, edit, wave = queue.popleft()
        folder = out / f"attempt_{attempt}"
        attempt += 1
        row = dict(candidate=str(folder), source=str(source), edit=label, wave=wave)
        try:
            design = _stage(folder, source, edit, rtl, interface, liberty)
            mapped = design["sha256"]["mapped.v"]
            if (mapped, wave) in seen:
                raise ValueError("Duplicate mapping and layout policy")
            seen.add((mapped, wave))
            row["mapped_sha256"] = mapped
            row["target_utilization"] = TARGET_UTILIZATION if wave else FALLBACK_UTILIZATION
            if wave:
                _plans(folder, design, liberty)
            report["routes_used"] += 1
            closure._route(folder, liberty, row["target_utilization"], 4)
            result, bounds, rc = _rescore(folder, design, liberty, platform, weights)
        except closure.REJECTIONS as error:
            closure._reject(report, row, error)
            if wave and "mapped_sha256" in row:
                queue.appendleft((source, label, edit, False))
            route.write_json(out / "physical.json", report)
            continue
        row.update(result)
        route.write_json(folder / "physical.json", row)
        report["variants"].append(row)
        report["variants"].sort(key=lambda item: (item["score"], item["candidate"]))
        report["ranked"] = [item["candidate"] for item in report["variants"]]
        if feedback and report["routes_used"] < routes and report["ranked"][0] == str(folder):
            try:
                edits = _proposals(folder, design, liberty, bounds, rc, weights, report)
                if edits:
                    _, label, child = edits[0]
                    queue.appendleft((folder, label, child, True))
            except closure.REJECTIONS as error:
                closure._reject(report, dict(source=str(folder), edit="feedback"), error)
        route.write_json(out / "physical.json", report)
    route.write_json(out / "physical.json", report)
    return report
