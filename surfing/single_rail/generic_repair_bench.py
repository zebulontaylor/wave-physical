"""Test an automatic repair against a fixed launch target.

From wave-physical, pass a generic_bench directory and a fresh output
directory. The default run proposes and proves edits using only the
first ranked route's training and fresh calibration traces. Use
--resume --qualify to route and test one proposed edit per selected kernel.
"""

import argparse
from pathlib import Path
from time import monotonic

from ..wires.report import digest
from . import generic_bench as bench


def _source(top, folder):
    """Bind the repair to the first physical rank before inspecting any traces."""
    report = bench._read(folder / "physical/physical.json")
    if not report["ranked"]:
        raise ValueError(f"{top} has no ranked route")
    candidate = Path(report["ranked"][0])
    if candidate.parent != folder / "physical":
        raise ValueError("ranked route is outside the benchmark directory")
    bench._ports(top, bench._read(candidate / "interface.json"))
    return candidate


def _plan(top, source, out, target_ps):
    from . import generic_repair

    candidate = _source(top, source)
    result = generic_repair.run(source, out, target_ps=target_ps, dry_run=True)
    if (Path(result["candidate"]) != candidate or result["target_ps"] != target_ps
            or result["physical"] is not None or result["qualification"] is not None):
        raise ValueError("repair changed the parent or ran a physical trial during planning")
    selected = result["selected"]
    record = dict(candidate=str(candidate), baseline_ps=result["baseline_ps"],
                  selected=selected, improved=result["improved"],
                  proposed=len(result["proposals"]), rejected=len(result["rejected"]),
                  repair_sha256=digest(out / "repair.json"))
    if selected is None:
        record.update(status="no_proposal")
    else:
        if selected["mapped_sha256"] != digest(out / "proposal/mapped.v"):
            raise ValueError("selected repair differs from the proved proposal")
        record["status"] = "planned"
    return record


def _verify(top, out, target_ps, repair, record):
    """Keep qualification and comparison separate from proposal selection."""
    trial = repair["qualification"]
    if trial is not None:
        record["dynamic"] = {k: trial.get(k) for k in (
            "candidate", "out", "period_ps", "read_ps", "launches", "fresh_occupied_pj", "error")}
    if not repair["passed"]:
        record.update(status="fail", error=(trial or {}).get("error", "repair rejected before qualification"))
        return
    if (not trial["passed"] or trial["period_ps"] != target_ps or trial["target_ps"] != target_ps
            or Path(trial["candidate"]) != Path(repair["child"])):
        raise ValueError("repair did not qualify its selected route at the exact target")
    candidate, interface, checked, vectors = bench.checked_trial(top, trial)
    if digest(candidate / "mapped.v") != record["selected"]["mapped_sha256"]:
        raise ValueError("routed child differs from the proved proposal")
    route = bench._read(candidate / "route/summary.json")
    record.update(status="pass", area_um2=route["cell_area_um2"], core_area_um2=route["core_area_um2"])
    if top == "dot4":
        comparison = bench._comparison(out / "comparison", candidate, interface, checked, vectors)
        record["comparison"] = comparison
        if not comparison["passed"]:
            record["status"] = "fail"


def _qualify(top, source, out, target_ps, record):
    from . import generic_repair

    if (record["candidate"] != str(_source(top, source))
            or record["repair_sha256"] != digest(out / "repair.json")):
        raise ValueError("repair inputs changed since planning")
    result = generic_repair.qualify(out)
    if (result["selected"] != record["selected"] or result["target_ps"] != target_ps
            or result["candidate"] != record["candidate"]):
        raise ValueError("repair selection changed during qualification")
    record["repair_sha256"] = digest(out / "repair.json")
    _verify(top, out, target_ps, result, record)


def run(source, out, tops=bench.TOPS, *, target_ps, resume=False, qualify=False):
    """Plan in a new directory or qualify previously planned repairs sequentially."""
    source, out = Path(source).resolve(), Path(out).resolve()
    if not tops or len(set(tops)) != len(tops) or not set(tops) <= set(bench.TOPS):
        raise ValueError("expected distinct kernel names from the manifest")
    if type(target_ps) is not int or target_ps <= 0:
        raise ValueError("expected a positive integer target in ps")
    if qualify and not resume:
        raise ValueError("plan the repairs before requesting --resume --qualify")
    path = out / "bench.json"
    sources = bench._sources()
    for file in Path(__file__).resolve().parent.glob("generic_repair*.py"):
        sources[str(file.relative_to(bench.KERNELS.parents[2]))] = digest(file)
    if resume:
        report = bench._read(path)
        if (report["source"] != str(source) or report["target_ps"] != target_ps
                or report["sources_sha256"] != sources):
            raise ValueError("source, target or compiler changed since planning")
    else:
        out.mkdir(parents=True, exist_ok=True)
        if any(out.iterdir()):
            raise FileExistsError(f"choose a fresh output directory instead of {out}")
        report = dict(source=str(source), target_ps=target_ps, sources_sha256=sources, kernels={})
    for top in tops:
        folder = out / top
        record = report["kernels"].get(top)
        if qualify and (record is None or record["status"] != "planned"):
            raise ValueError(f"{top} requires a planned repair before qualification")
        if not qualify and record is not None:
            raise ValueError(f"{top} already has a repair result")
        start = monotonic()
        try:
            if qualify:
                _qualify(top, source / top, folder, target_ps, record)
            else:
                record = _plan(top, source / top, folder, target_ps)
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            record = dict(record or {}, status="error", error=str(error))
        record["elapsed_s"] = round(record.get("elapsed_s", 0) + monotonic() - start, 2)
        report["kernels"][top] = record
        bench._write(path, report)
        print(top, record["status"], record.get("dynamic", record.get("selected", record.get("error"))),
              flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="directory from generic_bench")
    parser.add_argument("out", type=Path, help="separate repair directory")
    parser.add_argument("--tops", nargs="+", choices=bench.TOPS, default=bench.TOPS)
    parser.add_argument("--target-ps", type=int, required=True)
    parser.add_argument("--resume", action="store_true", help="add kernels or qualify existing proposals")
    parser.add_argument("--qualify", action="store_true", help="route and test each selected proposal once")
    args = parser.parse_args()
    report = run(args.source, args.out, args.tops, target_ps=args.target_ps,
                 resume=args.resume, qualify=args.qualify)
    expected = "pass" if args.qualify else "planned"
    return int(any(report["kernels"][top]["status"] != expected for top in args.tops))


if __name__ == "__main__":
    raise SystemExit(main())
