"""Benchmark the same single-rail compiler settings across the wave-array kernels.

From wave-physical, start with a fresh directory and run the static search.
Add --resume --routes 4 --qualify to route and test the selected circuits.
The dot comparison reads the archived P30 vectors only after the compiler
has chosen a circuit, a schedule and a fixed read delay.
"""

import argparse
import json
from math import isclose
from pathlib import Path
import sys
from time import monotonic

from ..wires.report import digest
from . import generic_vectors

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "wave-array" / "surfing"))
from kernels import reference


KERNELS = Path(reference.__file__).resolve().parent
TOPS = tuple(reference.MANIFEST)
P30 = Path(__file__).with_name("evidence") / "near_ns/short1220e116.json"


def _read(path):
    return json.loads(path.read_text())


def _write(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)


def _ports(top, interface):
    """Match the packed RTL order to the independent named-port reference."""
    if interface["top"] != top or interface["unused_inputs"]:
        raise ValueError(f"unexpected top or unused inputs in {top}")
    for direction in ("input", "output"):
        key = direction + "s"
        ports = [p for p in interface["ports"] if p["direction"] == direction]
        fields = [(p["name"], p["width"]) for p in ports]
        if (fields != list(reference.MANIFEST[top][key].items())
                or any(p["signed"] or p["offset"] or p["upto"] for p in ports)
                or [bit for p in ports for bit in p["bits"]] != interface[key]
                or interface[key] != [f"{direction[0]}{i}" for i in range(sum(w for _, w in fields))]):
            raise ValueError(f"{top} {key} differ from the kernel manifest")


def _expected(top, word):
    fields = reference.MANIFEST[top]
    inputs = {}
    for name, width in fields["inputs"].items():
        inputs[name] = word & ((1 << width) - 1)
        word >>= width
    if word:
        raise ValueError(f"input exceeds {top} port widths")
    result = reference.evaluate(top, inputs)
    packed = 0
    for name, width in reversed(fields["outputs"].items()):
        if not 0 <= result[name] < 1 << width:
            raise ValueError(f"reference overflow at {top}.{name}")
        packed = (packed << width) | result[name]
    return packed


def p30():
    """Load the audited baseline and preserve all seven original burst boundaries."""
    from . import qualification

    record = qualification.read(P30)
    if record["overall_verdict"] != "pass" or record["marker"] != 30:
        raise ValueError("expected the qualified P30 route")
    rows = {role: record[role] for role in qualification.ROLES}
    stress = record["stress"]
    rows.update(directed=stress["directed"], random=stress["random"],
                independent=stress["seed57441"])
    vectors = {role: [(int(word, 16), expected) for word, expected in
                      zip(burst["input_words"], burst["expected_words"], strict=True)]
               for role, burst in rows.items()}
    if sum(map(len, vectors.values())) != 68:
        raise ValueError("incomplete P30 vector set")
    return record, vectors


def check_bursts(top, interface, result, directory, vectors, *, fixed):
    """Audit the selected trial against the RTL reference and the frozen schedule.

    The directory contains one subdirectory per burst. A failed run can stop
    at its first failing burst. A passing run must cover the full workload.
    """
    _ports(top, interface)
    bursts = result["bursts"]
    if result["passed"] and bursts.keys() != vectors.keys():
        raise ValueError("missing qualification burst")
    if not bursts.keys() <= vectors.keys():
        raise ValueError("unexpected qualification burst")
    for role, burst in bursts.items():
        folder = Path(directory) / role
        meta = _read(folder / "meta.json")
        words, expected = map(list, zip(*vectors[role]))
        if expected != [_expected(top, word) for word in words]:
            raise ValueError(f"{top} {role} disagrees with the arithmetic reference")
        if (meta["words"] != words or meta["expected_words"] != expected
                or burst["expected_words"] != expected or burst["launches"] != len(words)
                or burst["meta_sha256"] != digest(folder / "meta.json")
                or burst["route_sha256"] != result["route_sha256"]
                or meta["route_sha256"] != result["route_sha256"]
                or meta["schedule"] != result["schedule"]
                or burst["period_ps"] != result["period_ps"]
                or burst["read_ps"] != result["read_ps"]
                or burst["fixed_read"] != (fixed or role != "training")):
            raise ValueError(f"{top} {role} changed the route, inputs, schedule or read")
        if (meta["corner"], meta["supply_v"], meta["temperature_c"], meta["step_ps"],
                meta["data_slew_ps"], meta["phase_slew_ps"], meta["output_load_ff"],
                burst["guard_ps"], burst["read_guard_ps"]) != ("tt", 1.8, 25, 5, 30, 40, 6, 30, 20):
            raise ValueError(f"{top} {role} changed the TT comparison conditions")
        if result["passed"] and (burst["verdict"] != "pass" or burst["errors"]
                                 or burst["observed_words"] != expected
                                 or burst["min_margin_ps"] < 20
                                 or any(bank["min_d_margin_ps"] < 30 for bank in burst["stages"])):
            raise ValueError(f"{top} {role} failed timing or arithmetic")


def match_energy(baseline, directory):
    folder = Path(directory) / "fresh"
    if not (folder / "results.json").exists():
        return None
    return compare_energy(baseline, _read(folder / "results.json"))


def compare_energy(baseline, burst):
    """Compare only fresh launch periods occupied by both circuits."""
    if burst["verdict"] != "pass":
        return None
    intervals = burst["intervals_pj"]
    fresh = baseline["fresh"]
    start = max(fresh["occupied_start"], burst["occupied_start"])
    end = fresh["launches"]
    if end != len(intervals) or start >= end:
        raise ValueError("no common occupied launch periods")
    p30_pj = sum(fresh["intervals_pj"][start:end]) / (end - start)
    measured = sum(intervals[start:end]) / (end - start)
    if not isclose(burst["occupied_pj"], sum(intervals[burst["occupied_start"]:end])
                   / (end - burst["occupied_start"]), abs_tol=1e-6):
        raise ValueError("fresh energy differs from the measured trace")
    return dict(first_launch=start, periods=end - start, p30_pj=round(p30_pj, 6),
                candidate_pj=round(measured, 6), change_pct=round(100 * (measured / p30_pj - 1), 3))


def _comparison(out, candidate, interface, trial, generic_vectors):
    """Run the fixed P30 postcheck once, without returning results to the compiler."""
    from . import generic_tune

    baseline, vectors = p30()
    p30_words = {word for rows in vectors.values() for word, _ in rows}
    overlap = {role: [f"{word:08x}" for word, _ in rows if word in p30_words]
               for role, rows in generic_vectors.items()}
    if overlap["holdout"]:
        raise ValueError("P30 comparison overlaps the generic holdout")
    # Measure the matching fresh words first so that a later failure
    # still leaves an energy comparison.
    replay = {"fresh": vectors["fresh"], **vectors}
    result = generic_tune.verify(out, candidate, interface=interface, schedule=trial["schedule"],
                                 bursts=replay, read_ps=trial["read_ps"])
    for key in ("schedule", "read_ps", "period_ps", "route_sha256"):
        if result[key] != trial[key]:
            raise ValueError(f"P30 comparison changed {key}")
    check_bursts("dot4", interface, result, out, vectors, fixed=True)
    period = baseline["schedule"]["period_ps"]
    area = baseline["route"]["cell_area_um2"]
    measured_area = trial["bursts"]["fresh"]["area_um2"]
    launches = sum(b["launches"] for b in result["bursts"].values())
    return dict(passed=result["passed"], launches=launches, roles=list(result["bursts"]),
                target_ps=period * 105 // 100, within_target=result["passed"] and
                100 * result["period_ps"] <= 105 * period,
                p30_period_ps=period, p30_area_um2=area,
                period_change_pct=round(100 * (result["period_ps"] / period - 1), 3),
                area_change_pct=round(100 * (measured_area / area - 1), 3),
                shared_words=overlap, energy=match_energy(baseline, out), error=result.get("error"),
                results=str(out / "summary.json"))


def _static(folder, top, search):
    entries = []
    for row in search["shortlist"]:
        candidate = folder / row["path"]
        interface = _read(candidate / "interface.json")
        _ports(top, interface)
        design = _read(candidate / "design.json")
        entries.append(dict(candidate=str(candidate), lowering=row["lowering"], score=row["score"],
                            banks=len(design["banks"]), mapped_sha256=digest(candidate / "mapped.v"),
                            **{k: row["estimate"][k] for k in ("period_ps", "area_um2", "energy_pj")}))
    return entries


def _routed(search):
    physical = search["physical"]
    rows = []
    for rank, variant in enumerate(physical["variants"], 1):
        candidate = Path(variant["candidate"])
        if physical["ranked"][rank - 1] != str(candidate):
            raise ValueError("route rank differs from the compiler's selection order")
        rows.append(dict(rank=rank, candidate=str(candidate), source=variant["source"],
                         edit=variant["edit"], score=variant["score"],
                         sta_period_ps=variant["schedule"]["min_period_ps"],
                         estimated_period_ps=variant["cost"]["period_ps"],
                         sampled_period_ps=variant["cost"]["sampled_period_ps"],
                         area_um2=variant["cost"]["area_um2"], core_area_um2=variant["core_area_um2"],
                         estimated_energy_pj=variant["cost"]["energy_pj"]))
    return rows


def checked_trial(top, winner):
    """Confirm a frozen trial against the selected route and independent reference."""
    candidate = Path(winner["candidate"])
    interface = _read(candidate / "interface.json")
    design = _read(candidate / "design.json")
    route = _read(candidate / "route/summary.json")
    out = Path(winner["out"])
    trial = _read(out / "summary.json")
    if (trial["passed"] != winner["passed"] or trial["route_sha256"] != route["sha256"]
            or any(trial[key] != winner[key] for key in ("period_ps", "read_ps", "launches"))
            or "holdout" in trial["calibration_roles"] or trial["launches"] != 24
            or trial["schedule_sha256"] != digest(out / "schedule.json")
            or trial["schedule"] != _read(out / "schedule.json")
            or trial["fresh_occupied_pj"] != trial["bursts"]["fresh"]["occupied_pj"]):
        raise ValueError("winner differs from the independent qualification result")
    vectors = generic_vectors.bursts(design)
    words = {word for rows in vectors.values() for word, _ in rows}
    if len(words) != 24:
        raise ValueError("generic qualification must cover 24 distinct words")
    check_bursts(top, interface, trial, out / trial["folder"], vectors, fixed=False)
    return candidate, interface, trial, vectors


def _qualify(folder, top, search, record):
    """Record each dynamic result, then compare the selected circuit without retuning."""
    winner = search["winner"]
    record["dynamic"] = [{key: row.get(key) for key in
                          ("candidate", "passed", "period_ps", "read_ps", "launches",
                           "fresh_occupied_pj", "error")} for row in search["qualification"]]
    if winner is None:
        record.update(status="fail", error="no candidate passed qualification")
        frozen = [row for row in search["qualification"] if row.get("schedule_sha256")]
        if top != "dot4" or not frozen:
            return
        winner = frozen[0]
    candidate, interface, trial, vectors = checked_trial(top, winner)
    if not trial["passed"]:
        record["comparison"] = _comparison(folder / "comparison", candidate, interface, trial, vectors)
        return
    route = _read(candidate / "route/summary.json")
    record.update(status="qualified", winner=dict(
        candidate=str(candidate), out=winner["out"], period_ps=trial["period_ps"],
        rank=search["physical"]["ranked"].index(str(candidate)) + 1,
        read_ps=trial["read_ps"], area_um2=route["cell_area_um2"],
        core_area_um2=route["core_area_um2"], fresh_occupied_pj=trial["fresh_occupied_pj"],
        launches=trial["launches"], banks=len(trial["schedule"]["stages"])))
    print(top, "qualified", record["winner"], flush=True)
    if top == "dot4":
        comparison = _comparison(folder / "comparison", candidate, interface, trial, vectors)
        record["comparison"] = comparison
        if not comparison["passed"] or not comparison["within_target"]:
            record["status"] = "fail"
            return
    record["status"] = "pass"


def _sources():
    """Bind each run to the compiler, timing, routing and measurement sources."""
    from . import route

    here = Path(__file__).resolve().parent
    files = {here / name for name in (
        "generic.py", "generic_arithmetic.py", "generic_balance.py", "generic_bench.py",
        "generic_cost.py", "generic_cutgen.py", "generic_exhaustive.py", "generic_frontend.py",
        "generic_hazards.py", "generic_physical.py", "generic_proof.py", "generic_rewrite.py",
        "generic_schedule.py", "generic_structural.py", "generic_transient.py", "generic_tree.py",
        "generic_tune.py", "generic_vectors.py")}
    files.update(here / name for name in (
        "map.py", "sizes.py", "predict.py", "cut_search.py", "pulse_groups.py", "screen.py",
        "balance.py", "balance.tcl", "moves.py", "rewrite.py", "retime.py",
        "pulse_schedule.py", "pulse_schedule.tcl", "window_fit.py", "fit_banks.py",
        "route.py", "route.tcl", "route.lib", "closure.py", "wave_place.py", "wave_place.tcl",
        "wave_route.py", "wave_route.tcl", "pulse_cell/probe.json", "pulse_cell/pulse_relay.spice",
        "pulse_cell/pulse_relay.lef", "check.py", "pulse_check.py", "spice.py"))
    files.update(route.ROOT.parent / "wave-eda" / "balance" / name
                 for name in ("__main__.py", "graph.py", "mixed.py", "physical.py"))
    files.update((KERNELS / "manifest.json", KERNELS / "reference.py"))
    return {str(p.relative_to(route.ROOT.parent)): digest(p) for p in sorted(files)}


def run(out, tops=TOPS, *, routes=0, qualify=False, resume=False):
    """Run the same compiler budget on each kernel and checkpoint each completed stage."""
    from . import generic

    out = Path(out).resolve()
    if not tops or len(set(tops)) != len(tops) or not set(tops) <= set(TOPS):
        raise ValueError("expected distinct kernel names from the manifest")
    if routes < 0 or (qualify and not routes):
        raise ValueError("qualification requires a positive route budget")
    path = out / "bench.json"
    if resume:
        report = _read(path)
    else:
        out.mkdir(parents=True, exist_ok=True)
        if any(out.iterdir()):
            raise FileExistsError(f"choose a fresh output directory instead of {out}")
        report = dict(kernels={})
    sources = _sources()
    if report.setdefault("sources_sha256", sources) != sources:
        raise ValueError("benchmark sources changed since the previous run")
    budget = dict(routes=routes, max_tunes=2, qualify=qualify)
    if routes and report.setdefault("budget", budget) != budget:
        raise ValueError("use the same physical budget for every kernel")
    _write(path, report)
    for top in tops:
        folder = out / top
        rtl = KERNELS / f"{top}.sv"
        record = report["kernels"].get(top)
        if record is not None:
            if record["status"] != "search" or not routes:
                raise ValueError(f"{top} already has a {record['status']} result")
            if record["rtl_sha256"] != digest(rtl) or record["search_sha256"] != digest(folder / "search.json"):
                raise ValueError(f"{top} RTL or static search changed since compilation")
        else:
            folder.mkdir()
            record = report["kernels"][top] = dict(rtl=str(rtl), rtl_sha256=digest(rtl))
        start = monotonic()
        try:
            if "static" not in record:
                search = generic.compile_rtl(folder, [rtl], top)
                if report.setdefault("options", search["options"]) != search["options"]:
                    raise ValueError("compiler settings differ across kernels")
                record.update(status="search", static=_static(folder, top, search),
                              search_sha256=digest(folder / "search.json"))
                _write(path, report)
                print(top, "static", record["static"], flush=True)
            if routes:
                search = generic.physical(folder, routes=routes, qualify=qualify, max_tunes=2)
                record.update(status="routed", routes=routes, routed=_routed(search),
                              rejected=search["physical"]["rejected"],
                              search_sha256=digest(folder / "search.json"))
                _write(path, report)
                print(top, "routed", record["routed"], flush=True)
                if not record["routed"]:
                    record.update(status="fail", error="no route passed the physical checks")
                elif qualify:
                    _qualify(folder, top, search, record)
        except (ValueError, OSError, KeyError, RuntimeError) as error:
            record.update(status="error", error=str(error))
        record["elapsed_s"] = round(record.get("elapsed_s", 0) + monotonic() - start, 2)
        _write(path, report)
        print(top, record["status"], record.get("winner", record.get("error", "")), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--tops", nargs="+", choices=TOPS, default=TOPS)
    parser.add_argument("--routes", type=int, default=0, help="maximum OpenROAD attempts per kernel")
    parser.add_argument("--qualify", action="store_true", help="train and check routed candidates at TT")
    parser.add_argument("--resume", action="store_true", help="continue a static search or add new kernels")
    args = parser.parse_args()
    report = run(args.out, args.tops, routes=args.routes, qualify=args.qualify, resume=args.resume)
    return int(any(report["kernels"][top]["status"] in ("fail", "error") for top in args.tops))


if __name__ == "__main__":
    raise SystemExit(main())
