"""Compile combinational SystemVerilog to a single-rail SKY130 pulse network.

The static search proves a shortlist. Routing can run as a separate step
with --resume. Only a routed candidate passing --qualify can win.
"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import shutil
import subprocess

from . import map as mapper, route
from ..wires.report import digest


WEIGHTS = (2., 1., 1.)
METRICS = ("period_ps", "area_um2", "energy_pj")


def score(estimate, weights=WEIGHTS):
    """Minimize a weighted product of period, cell area and energy per launch."""
    if (len(weights) != 3 or not any(weights)
            or any(not math.isfinite(w) or w < 0 for w in weights)):
        raise ValueError("expected three nonnegative metric weights, at least one positive")
    values = [estimate[k] for k in METRICS]
    if any(not math.isfinite(v) or v <= 0 for v in values):
        raise ValueError("expected positive finite timing, area and energy estimates")
    return math.prod(v ** w for v, w in zip(values, weights))


def assemble(graph, gates, inputs, outputs, interface, banks, assignment):
    design = mapper.assemble(graph, gates, inputs, outputs, banks, None, pulse=True,
                             assignment=assignment, interface=interface)
    design["unused_inputs"] = interface.get("unused_inputs", [])
    return design


def _write(path, data):
    # Preserve pin order for byte-for-byte Verilog replay.
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


@dataclass
class _Candidate:
    design: dict
    entry: dict


def _ranked(candidates):
    return sorted(candidates, key=lambda c: (c.entry["score"], c.entry["cells_sha256"]))


def _beam(candidates, width):
    """Try distinct cuts before spending the remaining slots on sibling edits."""
    leaders, siblings = {}, []
    for candidate in _ranked(candidates):
        key = candidate.entry["cut_sha256"]
        if key in leaders:
            siblings.append(candidate)
        else:
            leaders[key] = candidate
    return (list(leaders.values()) + siblings)[:width]


def _synthesize(out, rtl, top, liberty, options, report):
    from . import generic_frontend, generic_cutgen, generic_rewrite

    for lowering in options["lowerings"]:
        folder = out / lowering
        folder.mkdir()
        try:
            graph, gates, inputs, outputs, interface = generic_frontend.synthesize(
                folder, rtl, top, liberty, lowering=lowering)
        except ValueError as exc:
            report["rejected"].append(dict(steps=[lowering], error=str(exc)))
            continue
        # Logic simplification can remove different unused input loads in each mapping.
        reference = report.setdefault("interface", interface)
        if any(reference[k] != interface[k] for k in ("top", "ports", "inputs", "outputs")):
            raise ValueError("lowerings disagree on the RTL port interface")
        netlists = [(None, graph, gates)]
        if options["rewrites"]:
            netlists.extend(generic_rewrite.variants(graph, gates, inputs, outputs,
                                                     limit=options["rewrites"]))
        for rewrite, g, cells in netlists:
            for count in options["banks"]:
                steps = [lowering] + ([rewrite] if rewrite else []) + [f"{count} banks"]
                try:
                    cuts = generic_cutgen.cuts(g, cells, inputs, outputs, count,
                                               liberty=liberty, limit=options["variants"])
                    for label, assignment in cuts:
                        yield steps + [label], assemble(g, cells, inputs, outputs, interface,
                                                        count, assignment), None
                except ValueError as exc:
                    report["rejected"].append(dict(steps=steps, error=str(exc)))


def _search(out, rtl, top, liberty, options, report):
    from . import generic_cost

    seen = set()
    candidates = []

    def evaluate(proposals):
        for steps, design, parent in proposals:
            key = sha256(json.dumps(design["cells"], sort_keys=True).encode()).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            try:
                estimate = generic_cost.estimate(design, liberty=liberty)
                rank = score(estimate, options["weights"])
            except ValueError as exc:
                report["rejected"].append(dict(steps=steps, error=str(exc)))
                continue
            entry = dict(steps=steps, lowering=steps[0], banks=design["banks"],
                         cells_sha256=key, cut_sha256=parent or key,
                         estimate=estimate, score=rank,
                         feasible=estimate.get("feasible", True))
            candidates.append(_Candidate(design, entry))
            report["explored"].append(entry)

    def expand(parents, module):
        for parent in parents:
            try:
                for label, design in module.variants(parent.design, liberty=liberty,
                                                     limit=options["variants"]):
                    yield parent.entry["steps"] + [label], design, parent.entry["cut_sha256"]
            except ValueError as exc:
                report["rejected"].append(dict(steps=parent.entry["steps"], pass_name=module.__name__,
                                               error=str(exc)))

    evaluate(_synthesize(out, rtl, top, liberty, options, report))
    if options["rounds"]:
        from . import generic_balance, generic_structural, generic_tree
        for _ in range(options["rounds"]):
            for module in (generic_structural, generic_tree, generic_balance):
                evaluate(expand(_beam(candidates, options["beam"]), module))
    return _ranked(c for c in candidates if c.entry["feasible"])


def _prove(out, candidate, rtl, liberty, report):
    from . import generic_proof

    entry = candidate.entry
    source = out / entry["lowering"]
    folder = out / f'candidate_{len(report["shortlist"])}'
    folder.mkdir()
    for name in ("interface.json", "small.lib", "rtl.json", "arithmetic.json", "logic.json"):
        if (source / name).is_file():
            shutil.copyfile(source / name, folder / name)
    design = candidate.design
    _write(folder / "search_entry.json", entry)
    try:
        generic_proof.emit(folder, design)
        design["sha256"] = {"mapped.v": digest(folder / "mapped.v"), mapper.TT: report["liberty_sha256"]}
        _write(folder / "design.json", design)
        interface = json.loads((folder / "interface.json").read_text())
        proof = generic_proof.prove(folder, design, rtl, interface, liberty, lowering=entry["lowering"])
    except (ValueError, subprocess.SubprocessError) as exc:
        failed = folder.rename(out / f'rejected_{len(report["rejected"])}')
        report["rejected"].append(dict(steps=entry["steps"], path=failed.name, error=str(exc)))
        return
    if not report["shortlist"]:
        report["interface"] = interface
    report["shortlist"].append(dict(entry, path=folder.name, proof=proof))


def compile_rtl(out, rtl, top, *, banks=(1, 2, 3), beam=4, shortlist=3, variants=8,
                rewrites=4, rounds=1, lowerings=None, weights=WEIGHTS, liberty=None,
                routes=0, qualify=False, feedback=True, target_ps=None, max_tunes=2):
    """Search and prove alternatives. Keep each trial in a fresh directory."""
    from . import generic_frontend

    out = Path(out).resolve()
    rtl = [Path(p).resolve() for p in rtl]
    if liberty is None:
        liberty = Path(os.getenv("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT
    liberty = Path(liberty).resolve()
    if not rtl or not top:
        raise ValueError("provide at least one RTL file and a top module")
    if not banks or min(banks) < 1 or min(beam, shortlist, variants) < 1 or min(rewrites, rounds) < 0:
        raise ValueError("positive bank counts and search sizes required, rewrites and rounds may be zero")
    lowerings = list(generic_frontend.LOWERINGS if lowerings is None else lowerings)
    if (not lowerings or len(set(lowerings)) != len(lowerings)
            or not set(lowerings) <= set(generic_frontend.LOWERINGS)):
        raise ValueError(f"choose distinct lowerings from {generic_frontend.LOWERINGS}")
    if routes < 0 or (qualify and not routes) or (target_ps is not None and not qualify):
        raise ValueError("--target-ps requires --qualify, which requires a positive --routes budget")
    score(dict.fromkeys(METRICS, 1), weights)
    options = dict(banks=list(banks), beam=beam, shortlist=shortlist, variants=variants,
                   rewrites=rewrites, rounds=rounds, weights=list(weights), lowerings=lowerings)
    report = dict(top=top, rtl_sha256={str(p): digest(p) for p in rtl}, liberty=str(liberty),
                  liberty_sha256=digest(liberty), options=options, explored=[], rejected=[],
                  shortlist=[], physical=None, qualification=[], winner=None)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(f"choose a fresh output directory instead of {out}")
    ranked = _search(out, rtl, top, liberty, options, report)
    _write(out / "search.json", report)
    for candidate in ranked:
        _prove(out, candidate, rtl, liberty, report)
        if len(report["shortlist"]) >= shortlist:
            break
    _write(out / "search.json", report)
    if not report["shortlist"]:
        raise ValueError(f"no proved candidates, see {out / 'search.json'}")
    if routes:
        return physical(out, routes=routes, qualify=qualify, feedback=feedback,
                        target_ps=target_ps, max_tunes=max_tunes)
    return report


def physical(out, *, routes=1, qualify=True, feedback=True, target_ps=None, max_tunes=2):
    """Continue a proved search with sequential routing and optional SPICE tests."""
    from . import generic_physical

    out = Path(out).resolve()
    report = json.loads((out / "search.json").read_text())
    if routes < 1 or max_tunes < 1 or (target_ps is not None and (not qualify or target_ps < 1)):
        raise ValueError("provide positive budgets and use --target-ps only with --qualify")
    if not report["shortlist"] or report["physical"] is not None:
        raise ValueError("expected a proved search with no previous routing")
    rtl = [Path(p) for p in report["rtl_sha256"]]
    liberty = Path(report["liberty"])
    for path, expected in [*report["rtl_sha256"].items(), (liberty, report["liberty_sha256"])]:
        if digest(Path(path)) != expected:
            raise ValueError(f"input changed after search: {path}")
    candidates = [out / row["path"] for row in report["shortlist"]]
    for path, row in zip(candidates, report["shortlist"]):
        if digest(path / "mapped.v") != row["proof"]["sha256"]["mapped.v"]:
            raise ValueError(f"proved mapping changed: {path}")
    folder = out / "physical"
    folder.mkdir()
    report["physical"] = generic_physical.run(
        folder, candidates, routes=routes, rtl=rtl, interface=report["interface"], liberty=liberty,
        weights=report["options"]["weights"], feedback=feedback)
    _write(out / "search.json", report)
    if qualify:
        from . import generic_tune

        for i, candidate in enumerate(report["physical"]["ranked"][:max_tunes]):
            trial = out / f"qualify_{i}"
            trial.mkdir()
            interface = json.loads((Path(candidate) / "interface.json").read_text())
            row = generic_tune.run(trial, Path(candidate), interface=interface, period_ps=target_ps)
            row.update(candidate=str(candidate), out=str(trial))
            report["qualification"].append(row)
            if row["passed"] is True:
                report["winner"] = row
            _write(out / "search.json", report)
            # Never use holdout results to pick between candidates. A second
            # calibration is available only if the first failed before freeze.
            if row.get("schedule_sha256") or row["passed"]:
                break
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--rtl", nargs="+", type=Path)
    parser.add_argument("--top")
    parser.add_argument("--liberty", type=Path)
    parser.add_argument("--lowerings", nargs="+")
    parser.add_argument("--banks", nargs="+", type=int, default=[1, 2, 3])
    parser.add_argument("--beam", type=int, default=4)
    parser.add_argument("--shortlist", type=int, default=3)
    parser.add_argument("--variants", type=int, default=8, help="alternatives per cut or edit pass")
    parser.add_argument("--rewrites", type=int, default=4, help="pre-cut rewrites per mapping")
    parser.add_argument("--rounds", type=int, default=1, help="rounds of post-cut edits")
    parser.add_argument("--weights", type=float, nargs=3, metavar=("PERIOD", "AREA", "ENERGY"),
                        default=WEIGHTS, help="exponents for the ranking product")
    parser.add_argument("--resume", action="store_true", help="route a previously proved shortlist")
    parser.add_argument("--routes", type=int, default=0, help="maximum number of layout attempts")
    parser.add_argument("--no-feedback", action="store_false", dest="feedback")
    parser.add_argument("--qualify", action="store_true", help="test a routed option in SPICE")
    parser.add_argument("--target-ps", type=int, help="optional period for SPICE qualification")
    parser.add_argument("--max-tunes", type=int, default=2, help="maximum layout calibrations")
    args = parser.parse_args(argv)
    try:
        if args.resume:
            if args.rtl or args.top or args.liberty or args.lowerings:
                parser.error("--resume uses the original sources and synthesis settings")
            report = physical(args.out, routes=args.routes, qualify=args.qualify, feedback=args.feedback,
                              target_ps=args.target_ps, max_tunes=args.max_tunes)
        else:
            if not args.rtl or not args.top:
                parser.error("--rtl and --top are required for a new search")
            options = vars(args).copy()
            del options["resume"]
            report = compile_rtl(**options)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(json.dumps(dict(report=str(args.out / "search.json"), evaluated=len(report["explored"]),
                          proved=len(report["shortlist"]), winner=report["winner"]), indent=2))
    if args.qualify:
        return int(report["winner"] is None)
    return int(bool(args.routes) and not report["physical"]["ranked"])


if __name__ == "__main__":
    raise SystemExit(main())
