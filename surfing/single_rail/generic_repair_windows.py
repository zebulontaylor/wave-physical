"""Measure guarded relay timing for route repair using only calibration bursts.

Each relay bounds the delay from launch or the preceding E rise. A positive
shift moves E later relative to D. An added data delay has the opposite sign.
Pulse shape, X delay and reset can change after routing, so every new layout
needs its own qualification.
"""

from collections import defaultdict
from math import isfinite
from pathlib import Path

from surfing.tile.trace import edges
from surfing.wires.report import digest

from . import generic_transient, generic_tune as tune, generic_vectors, map as mapper, pulse_check


def _limits(lower, upper, center, reserve):
    """Move the common edge only as far as needed, centering narrow windows."""
    margin = min(reserve, (upper - lower) / 2)
    desired = max(lower + margin, min(center, upper - margin))
    return dict(lower_ps=round(lower, 3), upper_ps=round(upper, 3),
                center_ps=round((lower + upper) / 2, 4),
                min_shift_ps=round(lower - center, 4), max_shift_ps=round(upper - center, 4),
                shift_ps=round(desired - center, 4))


def intervals(design, fitted, *, period_ps, reserve_ps=2 * tune.STEP_PS):
    """Intersect per-relay constraints by E net and bank at the requested period.

    For the first bank D can change at the next launch. Later banks see
    the previous FAST fall instead. Its latest possible time must leave
    recovery before the next word. The midpoint minimizes the worst setup
    or hold deficit when no current common root delay fits.
    """
    if (type(period_ps) is not int or period_ps <= 0
            or not isfinite(reserve_ps) or reserve_ps < 0):
        raise ValueError("expected a positive integer period and nonnegative reserve")
    cells = [c for c in design["cells"] if c["type"] == mapper.RELAY]
    relays = {c["name"]: c for c in cells}
    if len(relays) != len(cells):
        raise ValueError("duplicate relay name in mapping")
    banks, rows = [], {}
    recovery = 0
    for index, stage in enumerate(fitted["stages"]):
        names = stage["relays"]
        if not names or not isfinite(stage["recovery_ps"]) or stage["recovery_ps"] < 0:
            raise ValueError(f"invalid fitted bank {index}")
        budget = period_ps - recovery
        lo = max(s for s, h in names.values())
        hi = budget - max(h for s, h in names.values())
        center = (lo + hi) / 2
        branches = defaultdict(list)
        for name, (setup, hold) in names.items():
            relay = relays.pop(name, None)
            if not relay or relay["stage"] != index or not all(map(isfinite, (setup, hold))):
                raise ValueError(f"invalid fitted relay {name} in bank {index}")
            net = relay["pins"]["E"]
            branches[net].append(name)
            rows[name] = dict(stage=index, setup_ps=setup, hold_ps=hold, e_net=net,
                              **_limits(setup, budget - hold, center, reserve_ps))
        branch_limits = {}
        for net, members in branches.items():
            low = max(rows[name]["lower_ps"] for name in members)
            high = min(rows[name]["upper_ps"] for name in members)
            branch_limits[net] = dict(relays=sorted(members), **_limits(low, high, center, reserve_ps))
        banks.append(dict(stage=index, budget_ps=round(budget, 3), recovery_ps=recovery,
                          lower_ps=round(lo, 3), upper_ps=round(hi, 3), center_ps=round(center, 4),
                          deficit_ps=round(max(0, lo - hi), 3), branches=branch_limits))
        recovery = stage["recovery_ps"]
    if relays or not rows:
        raise ValueError("incomplete fitted relay inventory")
    return dict(period_ps=period_ps, reserve_ps=reserve_ps, guard_ps=fitted["guard_ps"],
                eval_width_ps=fitted["eval_width_ps"], banks=banks, relays=rows)


def _leaf_bounds(samples, meta, time, volts):
    def fail(kind, pin, word, reason):
        raise ValueError(f"invalid {kind} at {pin}: {reason}")

    launches = meta["launches_ps"]
    for stage in meta["stages"]:
        clocks = pulse_check.clocks(stage, launches, meta["period_ps"], time, volts,
                                    meta["supply_v"], fail)
        for pulse in stage["pulses"]:
            pin = pulse["e"]
            opening, rise, fall, closing = zip(*clocks[pin], strict=True)
            rail = edges(time, volts[pin], .9 * meta["supply_v"])
            row = dict(
                eval_opening_ps=min(a - t - stage["eval_open_ps"]
                                    for a, t in zip(opening, launches, strict=True)),
                eval_closing_ps=max(b - t - stage["eval_close_ps"]
                                    for b, t in zip(closing, launches, strict=True)),
                min_eval_leaf_ps=min(b - a for a, b in zip(rise, fall, strict=True)),
                min_eval_high_90_ps=min(b - a for a, b in zip(
                    rail["rise_ps"], rail["fall_ps"], strict=True)))
            entry = samples.setdefault(pulse["name"], {})
            for key, value in row.items():
                compare = max if key == "eval_closing_ps" else min
                entry[key] = round(compare(value, entry.get(key, value)), 3)


def _collect(folder, design, route, vectors):
    if folder.is_symlink() or (folder / "schedule.json").is_symlink():
        raise ValueError("expected a local fit directory and schedule")
    schedule = tune._read(folder / "schedule.json")
    tune._validate(schedule, route)
    if "calibration" not in schedule:
        raise ValueError("expected a fitted schedule")
    results, samples, traces = {}, {}, {}
    read_ps = None
    for role in tune.CALIBRATION:
        path = folder / role
        if path.is_symlink() or any((path / name).is_symlink()
                                    for name in ("results.json", "meta.json", "trace.raw")):
            raise ValueError(f"expected local calibration files for {role}")
        result = results[role] = tune._read(path / "results.json")
        rows = vectors[role]
        meta, time, volts = tune._samples(path, schedule, rows, result)
        words, expected = map(list, zip(*rows, strict=True))
        if (result["route_sha256"] != route or meta["route_sha256"] != route
                or meta["corner"] != "tt" or meta["supply_v"] != 1.8
                or meta["step_ps"] != tune.STEP_PS or meta["guard_ps"] != tune.GUARD_PS
                or meta["input_ports"] != design["inputs"] or meta["output_ports"] != design["outputs"]
                or result["input_words"] != words or meta["expected_words"] != expected
                or result["sha256"] != meta["sha256"] or "run.sp" not in meta["sha256"]
                or any(Path(name).name != name or (path / name).is_symlink()
                       or digest(path / name) != checksum for name, checksum in meta["sha256"].items())):
            raise RuntimeError(f"changed route, conditions or deck in {path}")
        audit = generic_transient.audit(meta, time, volts, read_ps)
        if any(result[key] != value for key, value in audit.items()):
            raise RuntimeError(f"changed measurement in {path}")
        if not audit["read_ps"] or set(audit["errors"]) - {"d", "window"}:
            raise ValueError(f"unusable calibration in {path}")
        read_ps = audit["read_ps"]
        _leaf_bounds(samples, meta, time, volts)
        traces[role] = dict(words=len(rows), input_words=words, errors=audit["errors"],
                            meta_sha256=result["meta_sha256"], samples_sha256=result["samples_sha256"],
                            results_sha256=digest(path / "results.json"))
    # Keep E at the width demonstrated by both bursts. Reuse the same
    # midpoint check and output/reset reserves as automatic calibration.
    trial = tune._Trial(folder, schedule, results, {})
    fitted = tune._fit(trial, vectors, None, 0, width=schedule["eval_width_ps"])
    return fitted, traces, samples


def measure(candidate, trial, *, period_ps, reserve_ps=2 * tune.STEP_PS):
    """Re-audit the latest usable training and fresh pair, down to fit1.

    Both bursts must use the same fitted schedule and read delay. A seed
    or a standalone training burst cannot supply a repair window.
    """
    candidate, trial = Path(candidate), Path(trial)
    physical = tune._read(candidate / "physical.json")
    route = physical["route_sha256"]
    if (digest(candidate / "design.json") != route["design.json"]
            or digest(candidate / "mapped.v") != route["mapped.v"]):
        raise ValueError("candidate changed since routing")
    design = tune._read(candidate / "design.json")
    words = generic_vectors.word_bursts(len(design["inputs"]))
    vectors = {role: list(zip(words[role], generic_vectors.results(design, words[role]), strict=True))
               for role in tune.CALIBRATION}
    rejected = {}
    for index in range(tune.FIT_LIMIT, 0, -1):
        folder = trial / f"fit{index}"
        if not all((folder / role / "results.json").is_file() for role in tune.CALIBRATION):
            continue
        try:
            fitted, traces, samples = _collect(folder, design, route, vectors)
        except ValueError as error:
            rejected[folder.name] = str(error)
            continue
        result = intervals(design, fitted, period_ps=period_ps, reserve_ps=reserve_ps)
        for name, row in result["relays"].items():
            row.update(samples[name])
        return dict(result, fitted=fitted, source=folder.name, traces=traces,
                    schedule_sha256=digest(folder / "schedule.json"), route_sha256=route,
                    rejected=rejected)
    raise ValueError(f"no usable training and fresh pair in {trial}: {rejected}")
