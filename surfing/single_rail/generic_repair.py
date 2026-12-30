"""Repair the first ranked routed kernel at a requested launch period.

Run from wave-physical. SOURCE is a compiler output directory with a routed
shortlist and training and fresh traces for its first ranked layout.

    python3 -B -m surfing.single_rail.generic_repair SOURCE OUT --target-ps 1200 --dry-run
    python3 -B -m surfing.single_rail.generic_repair OUT --resume

The dry run reads only calibration bursts, projects the effect of each edit
and proves one proposal. Resume routes it once and gives the target period to
the tuner. Only the tuner can qualify the new layout.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from subprocess import SubprocessError

from ..wires.report import digest
from . import closure, generic_cost, generic_physical, generic_proof
from . import generic_structural, generic_tree, generic_tune, map as mapper, route, window_fit


def _read(path):
    return json.loads(path.read_text())


def _write(out, report):
    path = out / "repair.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)


def _source(source, liberty):
    """Read the physical ranking independently of subsequent qualification."""
    physical = source / "physical"
    report = _read(physical / "physical.json")
    if not report["ranked"]:
        raise ValueError("No audited layout in the physical ranking")
    candidate = Path(report["ranked"][0])
    if candidate.parent != physical or candidate.is_symlink():
        raise ValueError("First ranked candidate outside the source physical directory")
    row = _read(candidate / "physical.json")
    if row != report["variants"][0] or row["candidate"] != str(candidate):
        raise ValueError("First ranked candidate differs from its physical report")
    proof = _read(candidate / "proof.json")
    rtl = [Path(name) for name in proof["rtl_sha256"]]
    interface = _read(candidate / "interface.json")
    design = generic_physical._check_proof(candidate, rtl, interface, liberty)
    platform = {name: digest(liberty.parent / name) for name in route.PLATFORM}
    summary = closure._audit(candidate, platform)
    schedule = candidate / "schedule.json"
    if (row["route_sha256"] != summary["sha256"] or row["schedule_sha256"] != digest(schedule)
            or row["schedule"] != _read(schedule)
            or row["mapped_sha256"] != digest(candidate / "mapped.v")):
        raise ValueError("Source route or static schedule changed after ranking")
    return candidate, design, interface, rtl, report["weights"]


def _edits(design, liberty, rc, fitted, target_ps):
    """Try data and clock changes alone and on the same relay inventory."""
    from . import generic_repair_data, generic_repair_tree

    data = list(generic_repair_data.variants(
        design, liberty=liberty, rc=rc, limits=fitted, target_ps=target_ps))
    trees = list(generic_repair_tree.variants(
        design, liberty=liberty, rc=rc, fitted=fitted, target_ps=target_ps))
    yield from data
    yield from trees
    yield from generic_structural.variants(design, liberty=liberty, rc=rc)
    # Preserve edited D wiring when rebuilding the clock nets, even when
    # the data and pulse trees use the same buffer master.
    _, _, original = generic_tree._parent(design)
    for tree_label, tree in trees:
        _, _, topology = generic_tree._parent(tree)
        changed = {root: branch for root, branch in topology.items() if branch != original[root]}
        for data_label, padded in data:
            yield f"{data_label}+{tree_label}", generic_repair_tree._replace(padded, changed, original)


def _projection(child, liberty, rc, connections, fitted, reference, words):
    """Transfer measured limits using changes in the loaded timing model."""
    from . import generic_repair_tree

    pins = generic_physical._connections(child)
    shared = {net: value for net, value in rc.items()
              if net in pins and pins[net] == connections[net]}
    model = generic_cost._Timing(child, liberty, shared, partial_rc=True)
    projected = window_fit.project(fitted, model.bounds, reference=reference, lead_ps="auto")
    if not generic_repair_tree._rails(fitted, projected, reference, model.bounds):
        raise ValueError("Insufficient projected rail dwell")
    cost = generic_cost.estimate(child, liberty=liberty, rc=shared, partial_rc=True, words=words)
    if not cost["feasible"]:
        raise ValueError(cost["rejection"])
    return dict(projected_ps=projected["min_period_ps"], area_um2=cost["area_um2"],
                energy_pj=cost["energy_pj"], static_ps=cost["static_period_ps"],
                reused_nets=len(shared))


def _select(design, liberty, rc, calibration, words, report):
    """Prefer a lower projected floor, then less area and energy at that floor."""
    target = report["target_ps"]
    fitted = calibration["fitted"]
    if target >= fitted["min_period_ps"]:
        return None
    reference = generic_cost.timing(design, liberty=liberty, rc=rc)
    connections = generic_physical._connections(design)
    seen = {design["sha256"]["mapped.v"]}
    ranked = []
    for label, child in _edits(design, liberty, rc, fitted, target):
        try:
            generic_proof.check(child)
            _, text = next(generic_proof._netlists(child))
            mapped = sha256(text.encode()).hexdigest()
            if mapped in seen:
                continue
            seen.add(mapped)
            row = _projection(child, liberty, rc, connections, fitted, reference, words)
        except (ValueError, KeyError, RuntimeError, OverflowError) as error:
            report["rejected"].append(dict(label=label, error=str(error)))
            continue
        row.update(label=label, mapped_sha256=mapped, meets_target=row["projected_ps"] <= target)
        report["proposals"].append(row)
        if row["projected_ps"] < report["baseline_ps"]:
            key = row["projected_ps"], row["area_um2"], row["energy_pj"], mapped
            ranked.append((key, row, child))
    if not ranked:
        return None
    _, report["selected"], child = min(ranked, key=lambda item: item[0])
    return child


def run(source, out, *, target_ps, dry_run=False, liberty=None):
    """Select one provable repair from the first static route and calibration pair."""
    from . import generic_repair_windows

    source, out = Path(source).resolve(), Path(out).resolve()
    if type(target_ps) is not int or target_ps <= 0:
        raise ValueError("Expected a positive integer target period in ps")
    if liberty is None:
        liberty = Path(os.getenv("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT
    liberty = Path(liberty).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(f"Expected a fresh output directory at {out}")
    candidate, design, interface, rtl, weights = _source(source, liberty)
    trial = source / "qualify_0"
    calibration = generic_repair_windows.measure(candidate, trial, period_ps=target_ps)
    report = dict(source=str(source), candidate=str(candidate), interface=interface, weights=weights,
                  source_proof_sha256=digest(candidate / "proof.json"),
                  liberty=str(liberty), target_ps=target_ps, calibration=calibration,
                  baseline_ps=calibration["fitted"]["min_period_ps"], proposals=[], rejected=[],
                  selected=None, improved=False, passed=False, physical=None, child=None,
                  qualification=None)
    words = [word for role in generic_tune.CALIBRATION
             for word in calibration["traces"][role]["input_words"]]
    rc = _read(candidate / "route/rc.json")
    child = _select(design, liberty, rc, calibration, words, report)
    if child is not None:
        stage = out / "proposal"
        try:
            proved = generic_physical._stage(stage, candidate, child, rtl, interface, liberty)
            if proved["sha256"]["mapped.v"] != report["selected"]["mapped_sha256"]:
                raise ValueError("Proved mapping differs from selected edit")
        except (ValueError, OSError, RuntimeError, SubprocessError) as error:
            report["rejected"].append(dict(label=report["selected"]["label"], error=str(error)))
            report["selected"] = None
            _write(out, report)
            return report
        report["selected"]["proof_sha256"] = digest(stage / "proof.json")
        report["improved"] = True
    _write(out, report)
    if dry_run or child is None:
        return report
    return qualify(out)


def qualify(out):
    """Resume a proved proposal once. The requested period stays fixed."""
    out = Path(out).resolve()
    report = _read(out / "repair.json")
    stage = out / "proposal"
    if not report["improved"] or report["physical"] is not None:
        raise ValueError("Expected an untried, proved repair proposal")
    selected = report["selected"]
    if (digest(stage / "proof.json") != selected["proof_sha256"]
            or digest(stage / "mapped.v") != selected["mapped_sha256"]):
        raise ValueError("Repair proposal changed after selection")
    liberty = Path(report["liberty"])
    source = Path(report["source"])
    candidate, _, interface, rtl, weights = _source(source, liberty)
    if (str(candidate) != report["candidate"] or interface != report["interface"]
            or weights != report["weights"] or digest(candidate / "proof.json") != report["source_proof_sha256"]
            or _read(candidate / "physical.json")["route_sha256"] != report["calibration"]["route_sha256"]
            or report["target_ps"] != report["calibration"]["period_ps"]):
        raise ValueError("Repair inputs changed after selection")
    generic_physical._check_proof(stage, rtl, interface, liberty)
    physical = generic_physical.run(out / "physical", [stage], routes=1, rtl=rtl,
                                    interface=interface, liberty=liberty,
                                    weights=report["weights"], feedback=False)
    report["physical"] = physical
    _write(out, report)
    if not physical["ranked"]:
        return report
    child = Path(physical["ranked"][0])
    if digest(child / "mapped.v") != selected["mapped_sha256"]:
        raise ValueError("Routed mapping differs from the selected edit")
    trial = out / "qualify_0"
    result = generic_tune.run(trial, child, interface=interface, period_ps=report["target_ps"])
    result.update(candidate=str(child), out=str(trial))
    report.update(qualification=result, child=str(child))
    if result["passed"] and result["period_ps"] != report["target_ps"]:
        raise ValueError("Tuner qualified a different launch period")
    report["passed"] = result["passed"]
    _write(out, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", nargs="?", type=Path)
    parser.add_argument("--target-ps", type=int)
    parser.add_argument("--liberty", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.resume:
            if args.out or args.target_ps is not None or args.liberty or args.dry_run:
                parser.error("--resume takes only the existing repair directory")
            report = qualify(args.source)
        else:
            if args.out is None or args.target_ps is None:
                parser.error("provide SOURCE OUT --target-ps N")
            report = run(args.source, args.out, target_ps=args.target_ps, dry_run=args.dry_run,
                         liberty=args.liberty)
    except (ValueError, OSError, RuntimeError, KeyError, SubprocessError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps({key: report[key] for key in (
        "target_ps", "baseline_ps", "selected", "improved", "child", "passed")}, indent=2))
    return int(not (report["improved"] if args.dry_run else report["passed"]))


if __name__ == "__main__":
    raise SystemExit(main())
