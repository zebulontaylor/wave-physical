"""Run the timing-directed probe on the first ranked route of each kernel.

ROOT contains official and repair directories from the generic benchmark and
its optional repair run. Prefer a ranked repair, otherwise take the original
route. Commit all choices before simulating the first kernel. The matched
dot comparison runs after the independent burst at the same fixed read.
"""

import argparse
from pathlib import Path
from time import monotonic

from surfing.wires.report import digest

from . import generic_bench as bench, generic_probe_tune as tuner


def select(root, top):
    """Choose only from physical rankings, regardless of prior qualification."""
    for name in ("repair", "official"):
        folder = root / name / top / "physical"
        path = folder / "physical.json"
        if not path.is_file():
            continue
        physical = bench._read(path)
        if not physical["ranked"]:
            continue
        row = physical["variants"][0]
        candidate = Path(physical["ranked"][0])
        if candidate.parent != folder or candidate.is_symlink() or row != bench._read(candidate / "physical.json"):
            raise ValueError(f"{top} ranking changed")
        bench._ports(top, bench._read(candidate / "interface.json"))
        return dict(candidate=str(candidate), source=name, rank=1, physical_sha256=digest(path),
                    area_um2=row["cost"]["area_um2"], core_area_um2=row["core_area_um2"])
    raise ValueError(f"no ranked route for {top}")


def _postcheck(out, candidate, interface, result, vectors):
    if not result["passed"] or not result["bursts"]["independent"]["passed"]:
        raise ValueError("independent qualification required before comparison")
    baseline, terms = bench.p30()
    reference_words = {w for rows in terms.values() for w, _ in rows}
    overlap = {role: sorted(w for w, _ in rows if w in reference_words) for role, rows in vectors.items()}
    trial = tuner.verify(out / "comparison", candidate, interface=interface, frozen=out,
                         bursts={"fresh": terms["fresh"], **terms})
    if any(result[k] != trial[k] for k in ("period_ps", "read_ps", "route_sha256", "schedule_sha256")):
        raise ValueError("frozen comparison changed")
    bench.check_bursts("dot4", interface, trial, out / "comparison", terms, fixed=True)
    return dict(passed=trial["passed"], roles=list(trial["bursts"]), launches=trial["launches"],
                error=trial.get("error"), results=str(out / "comparison/summary.json"),
                energy=bench.match_energy(baseline, out / "comparison"),
                p30_area_um2=baseline["route"]["cell_area_um2"], p30_period_ps=baseline["schedule"]["period_ps"],
                shared_words=overlap, within_target=trial["passed"] and result["meets_target"])


def _sources():
    sources = bench._sources()
    for name in ("generic_probe.py", "generic_probe_tune.py", "generic_probe_bench.py"):
        file = Path(__file__).resolve().with_name(name)
        sources[str(file.relative_to(bench.KERNELS.parents[2]))] = digest(file)
    return sources


def run(root, out, *, target_ps, plan_only=False):
    root, out = Path(root).resolve(), Path(out).resolve()
    if type(target_ps) is not int or target_ps <= 0:
        raise ValueError("expected a positive integer target period")
    report = dict(source=str(root), target_ps=target_ps, sources_sha256=_sources(),
                  kernels={top: select(root, top) for top in bench.TOPS})
    for top, row in report["kernels"].items():
        row.update(out=str(out / top), status="queued")
        print(top, row["candidate"], flush=True)
    if plan_only:
        return report
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(f"expected a fresh output directory at {out}")
    path = out / "bench.json"
    bench._write(path, report)
    for top, row in report["kernels"].items():
        candidate = Path(row["candidate"])
        interface = bench._read(candidate / "interface.json")
        folder = out / top
        start = monotonic()
        row["status"] = "running"
        bench._write(path, report)
        try:
            result = tuner.run(folder, candidate, interface=interface, target_ps=target_ps)
            row.update({k: result.get(k) for k in (
                "passed", "meets_target", "period_ps", "projected_min_period_ps", "read_ps",
                "fresh_occupied_pj", "launches", "error", "independent_seed")})
            row["summary_sha256"] = digest(folder / "summary.json")
            row["status"] = "qualified" if result["passed"] else "fail"
            print(top, row, flush=True)
            bench._write(path, report)
            if result["passed"]:
                words = bench._read(folder / "selection.json")["words"]
                vectors = {name: [(w, bench._expected(top, w)) for w in stream]
                           for name, stream in words.items()}
                bench.check_bursts(top, interface, result, folder / "verified", vectors, fixed=False)
                if top == "dot4":
                    row["comparison"] = _postcheck(folder, candidate, interface, result, vectors)
                    print(top, row["comparison"], flush=True)
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            row.update(status="error", error=str(error))
        row["elapsed_s"] = round(monotonic() - start, 2)
        bench._write(path, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--target-ps", type=int, required=True)
    parser.add_argument("--plan-only", action="store_true", help="print the selected layouts without simulation")
    args = parser.parse_args(argv)
    try:
        report = run(**vars(args))
    except (ValueError, RuntimeError, OSError, KeyError) as error:
        parser.exit(1, f"{error}\n")
    if args.plan_only:
        return 0
    return int(any(row["status"] != "qualified" or
                   not row.get("comparison", {}).get("passed", True)
                   for row in report["kernels"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
