"""Fit a routed kernel once with timing-selected stress inputs at TT.

Run from wave-physical with the routed candidate and a fresh directory.

    python3 -B -m surfing.single_rail.generic_probe_tune CANDIDATE OUT --target-ps 1200

The target is the preferred launch interval. The fit adds spacing if the
measured windows need it. summary.json records timing success separately
from meeting the target. The final independent burst uses a new seed and
excludes every input considered by the probe model.
"""

import argparse
from hashlib import sha256
from math import floor
import os
from pathlib import Path

from surfing.tile.trace import payload_sha256, read_raw
from surfing.wires.report import digest

from . import generic_physical, generic_schedule, generic_transient, generic_tune as tune
from . import generic_vectors, map as mapper, route, window_fit


ROLES = ("training", "fresh", "probe")
GUARD = tune.GUARD_PS
STEP = tune.STEP_PS


def _candidate(folder, interface, liberty):
    """Read the proved mapping, static plan and extracted loads for this route."""
    physical = tune._read(folder / "physical.json")
    hashes = tune._read(folder / "route/summary.json")["sha256"]
    proof = tune._read(folder / "proof.json")
    design = generic_physical._check_proof(folder, [Path(p) for p in proof["rtl_sha256"]],
                                           interface, liberty)
    static = tune._read(folder / "schedule.json")
    rc_path = folder / "route/rc.json"
    if (physical["route_sha256"] != hashes or physical["schedule"] != static
            or physical["schedule_sha256"] != digest(folder / "schedule.json")
            or hashes["design.json"] != digest(folder / "design.json")
            or hashes["mapped.v"] != digest(folder / "mapped.v")
            or hashes["rc.json"] != digest(rc_path) or "calibration" in static):
        raise ValueError("route, static timing or mapping changed after ranking")
    tune._validate(static, hashes)
    # Start FAST early enough to tolerate a guard of extra leaf skew. Give
    # setup, next-wave hold and recovery room in the initial deck.
    lead = max(stage["advance_ps"] for stage in static["stages"]) + GUARD
    seed = generic_schedule.choose(static["stages"], guard_ps=GUARD, reserve_ps=3 * GUARD,
                                   advance_ps=lead, eval_width_ps=static["eval_width_ps"])
    return design, hashes, seed, tune._read(rc_path)


def _selection(design, hashes, liberty, rc):
    from . import generic_probe

    width = len(design["inputs"])
    generic = generic_vectors.word_bursts(width)
    pool = list(generic_probe.pool(width))
    challenge = list(generic_probe.challenge(design, liberty=liberty, rc=rc))
    reserved = {w for words in generic.values() for w in words}
    if (len(challenge) != 8 or len(set(challenge)) != 8
            or not set(challenge) <= set(pool) or reserved.intersection(challenge)):
        raise ValueError("probe must supply eight new words drawn from the model pool")
    excluded = reserved.union(pool)
    if (1 << width) - len(excluded) < 8:
        raise ValueError("fewer than eight independent inputs remain outside the model pool")
    # Commit to an independent stream before observing any transistor samples.
    tag = "cold single-rail TT " + hashes["design.spef"]
    seed = int.from_bytes(sha256(tag.encode()).digest()[:8], "big")
    independent = generic_vectors._draw(width, seed, excluded)
    words = {role: generic[role] for role in tune.CALIBRATION}
    words.update(probe=challenge, independent=independent)
    return dict(pool=pool, words=words, independent_seed=seed)


def _measure(path, schedule, result):
    """Bind a fresh calibration report to its native samples before fitting."""
    if path.name not in ROLES:
        raise ValueError("independent inputs cannot enter calibration")
    meta = tune._read(path / "meta.json")
    raw = path / "trace.raw"
    if (meta["schedule"] != schedule or meta["words"] != result["input_words"]
            or digest(path / "meta.json") != result["meta_sha256"]
            or payload_sha256(raw) != result["samples_sha256"]):
        raise ValueError(f"changed calibration inputs in {path}")
    time, volts = read_raw(raw, meta["stop_ps"])
    read = result["read_ps"] if result["fixed_read"] else None
    audit = generic_transient.audit(meta, time, volts, read)
    if any(result[k] != v for k, v in audit.items()):
        raise ValueError(f"changed calibration measurements in {path}")
    # Retain the static deadlines for banks without a high pulse in this burst.
    for stage, limits in zip(audit["stages"], schedule["stages"], strict=True):
        for key in ("x", "reset"):
            if stage[f"max_{key}_delay_ps"] is None:
                stage[f"max_{key}_delay_ps"] = limits[f"{key}_late_ps"]
    return window_fit._measure(meta, time, volts, read, audit=audit)[0]


def _fit(out, seed, report):
    """Find the shortest period with a full extra data guard on each moving edge."""
    bursts = report["calibration"]
    if set(bursts) != set(ROLES):
        raise ValueError("expected exactly training, fresh and probe calibration")
    banks = None
    traces = {}
    for role in ROLES:
        path = out / "seed" / role
        result = bursts[role]
        observed = _measure(path, seed, result)
        if banks is None:
            banks = observed
        else:
            window_fit._merge(banks, observed)
        traces[role] = dict(samples_sha256=result["samples_sha256"], meta_sha256=result["meta_sha256"],
                            words=result["launches"], errors=result["errors"])
    source = dict(method="pooled calibration windows", source="seed", traces=traces,
                  source_period_ps=seed["period_ps"], source_eval_width_ps=seed["eval_width_ps"],
                  source_read_ps=bursts["training"]["read_ps"],
                  source_leads_ps=[bank["advance_ps"] for bank in banks],
                  step_ps=STEP, corner="tt", supply_v=1.8, route_sha256=report["route_sha256"],
                  selection_sha256=report["selection_sha256"], extra_guard_ps=GUARD)
    for bank in banks:
        for edge in ("x", "reset"):
            bank[f"{edge}_estimate_ps"] = bank[f"measured_max_{edge}_ps"] + 2 * STEP

    # Charge a ps to each side of the high rail per ps of E shortening.
    # Preserve one full guard above 90% on the weakest measured leaf.
    dwell = min(b["measured_min_e_high_90_ps"] for b in banks)
    width = max(41, seed["eval_width_ps"] - floor(max(0, dwell - GUARD) / 2))

    def solve(period):
        return window_fit._solve(banks, source, period, width, "auto", 0)

    def guarded(plan):
        margins = plan["calibration"]["projected_safety_ps"]
        return all(v >= GUARD for key, v in margins.items() if not key.endswith("_lead"))

    minimum = solve(None)["min_period_ps"]
    # The first bank shares the period between two data edges. Later banks
    # also share it with the preceding FAST recovery. Lead is set separately.
    low = max(minimum, report["target_ps"])
    high = max(low, minimum + 3 * GUARD + STEP)
    while low < high:
        mid = (low + high) // 2
        if guarded(solve(mid)):
            high = mid
        else:
            low = mid + 1
    plan = solve(low)
    if not guarded(plan):
        raise ValueError("insufficient projected setup, hold, tail or reset reserve")
    plan["calibration"]["reserve_ps"] = low - minimum
    return plan


def _validate(plan, report):
    calibration = plan["calibration"]
    if (set(calibration["traces"]) != set(ROLES)
            or calibration["selection_sha256"] != report["selection_sha256"]
            or calibration["route_sha256"] != report["route_sha256"]
            or calibration["corner"] != "tt" or calibration["step_ps"] != STEP
            or calibration["supply_v"] != 1.8 or plan["guard_ps"] != GUARD
            or any(calibration["traces"][role]["samples_sha256"]
                   != report["calibration"][role]["samples_sha256"] for role in ROLES)):
        raise ValueError("changed probe calibration or route")
    for width, stage in zip(plan["widths_ps"], plan["stages"], strict=True):
        if (stage["min_eval_ps"] != plan["eval_width_ps"] - window_fit.APERTURE_PS
                or stage["min_leaf_ps"] != width - window_fit.APERTURE_PS):
            raise ValueError("invalid pulse width guard")


def _run(out, candidate, interface, liberty, report):
    design, hashes, seed, rc = _candidate(candidate, interface, liberty)
    selected = _selection(design, hashes, liberty, rc)
    route.write_json(out / "selection.json", selected)
    initial = out / "seed"
    initial.mkdir()
    route.write_json(initial / "schedule.json", seed)
    report.update(route_sha256=hashes, static_period_ps=seed["period_ps"],
                  selection_sha256=digest(out / "selection.json"),
                  seed_schedule_sha256=digest(initial / "schedule.json"),
                  proof_sha256=digest(candidate / "proof.json"),
                  independent_seed=selected["independent_seed"])
    rows = {role: list(zip(words, generic_vectors.results(design, words), strict=True))
            for role, words in selected["words"].items()}
    read_ps = None
    for role in ROLES:
        result = tune._burst(initial / role, candidate, interface, hashes, seed, rows[role], read_ps)
        report["calibration"][role] = result
        route.write_json(out / "summary.json", report)
        if not result["read_ps"] or set(result["errors"]) - {"window", "d"}:
            raise ValueError(f"unusable {role} calibration: {result['errors']}")
        read_ps = result["read_ps"]

    plan = _fit(out, seed, report)
    _validate(plan, report)
    frozen = out / "verified"
    frozen.mkdir()
    route.write_json(out / "schedule.json", plan)
    report.update(schedule=plan, folder=frozen.name, schedule_sha256=digest(out / "schedule.json"),
                  period_ps=plan["period_ps"], projected_min_period_ps=plan["min_period_ps"])
    # The read is trained on the new waveform once. Keep this choice on disk
    # before replaying either of the other calibration streams or the unseen one.
    training = tune._burst(frozen / "training", candidate, interface, hashes, plan, rows["training"], None)
    report["bursts"]["training"] = training
    report.update(read_ps=training["read_ps"], launches=training["launches"])
    if not training["passed"]:
        raise ValueError(f"final training failed: {training['errors']}")
    choice = {key: report[key] for key in ("schedule_sha256", "selection_sha256", "route_sha256",
                                          "period_ps", "read_ps", "target_ps")}
    choice["training_samples_sha256"] = training["samples_sha256"]
    route.write_json(out / "frozen.json", choice)
    report["frozen_sha256"] = digest(out / "frozen.json")
    route.write_json(out / "summary.json", report)
    tune._replay(out, candidate, interface, report,
                 {role: rows[role] for role in ("fresh", "probe", "independent")})
    for path in ("selection", "schedule", "frozen"):
        if digest(out / f"{path}.json") != report[f"{path}_sha256"]:
            raise ValueError(f"{path} changed during verification")
    report["meets_target"] = report["period_ps"] <= report["target_ps"]


def run(out, candidate, *, interface, target_ps, liberty=None):
    """Generate all seven bursts from scratch without reading previous trials."""
    out, candidate = Path(out).resolve(), Path(candidate).resolve()
    report = tune._start(out)
    report.update(candidate=str(candidate), out=str(out), target_ps=target_ps, meets_target=False,
                  calibration_roles=list(ROLES), calibration={})
    if liberty is None:
        liberty = Path(os.environ.get("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT
    try:
        if type(target_ps) is not int or target_ps <= 0:
            raise ValueError("expected a positive integer target period in ps")
        _run(out, candidate, interface, Path(liberty).resolve(), report)
    except tune.FAILURES as error:
        report.update(error=str(error), passed=False)
    route.write_json(out / "summary.json", report)
    return report


def verify(out, candidate, *, interface, frozen, bursts):
    """Replay an external workload only after independent qualification succeeds."""
    out, candidate, frozen = (Path(p).resolve() for p in (out, candidate, frozen))
    report = tune._start(out)
    try:
        trial = tune._read(frozen / "summary.json")
        choice = tune._read(frozen / "frozen.json")
        plan = tune._read(frozen / "schedule.json")
        _validate(plan, trial)
        if (not bursts or not trial["passed"] or not trial["bursts"]["independent"]["passed"]
                or set(trial["bursts"]) != {*ROLES, "independent"}
                or trial["schedule"] != plan
                or trial["route_sha256"] != tune._read(candidate / "route/summary.json")["sha256"]
                or trial["bursts"]["training"]["samples_sha256"] != choice["training_samples_sha256"]
                or any(choice[key] != trial[key] for key in (
                    "route_sha256", "period_ps", "read_ps", "schedule_sha256", "selection_sha256"))
                or any(digest(frozen / f"{key}.json") != trial[f"{key}_sha256"]
                       for key in ("selection", "schedule", "frozen"))):
            raise ValueError("expected a qualified, unchanged route, schedule and read")
        design = tune._read(candidate / "design.json")
        vectors = {role: generic_vectors.verify(design, rows) for role, rows in bursts.items()}
        if not all(role.isidentifier() for role in vectors):
            raise ValueError("expected named bursts")
        route.write_json(out / "schedule.json", plan)
        report.update(choice, folder=".", schedule=plan, frozen_sha256=trial["frozen_sha256"],
                      fresh_occupied_pj=None)
        failed = []
        for role, rows in vectors.items():
            result = tune._burst(out / role, candidate, interface, choice["route_sha256"], plan,
                                 rows, choice["read_ps"])
            report["bursts"][role] = result
            report["launches"] += result["launches"]
            if role == "fresh":
                report["fresh_occupied_pj"] = result["occupied_pj"]
            if not result["passed"]:
                failed.append(role)
            route.write_json(out / "summary.json", report)
        if failed:
            raise ValueError(f"fixed-read failures in {', '.join(failed)}")
        report["passed"] = True
    except tune.FAILURES as error:
        report["error"] = str(error)
    route.write_json(out / "summary.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--target-ps", type=int, required=True)
    parser.add_argument("--liberty", type=Path)
    args = parser.parse_args(argv)
    try:
        report = run(args.out, args.candidate, target_ps=args.target_ps, liberty=args.liberty,
                     interface=tune._read(args.candidate / "interface.json"))
    except tune.FAILURES as error:
        parser.exit(1, f"{error}\n")
    print({key: report.get(key) for key in ("passed", "target_ps", "period_ps", "meets_target",
                                            "read_ps", "fresh_occupied_pj", "launches", "error")})
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
