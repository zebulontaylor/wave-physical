"""Fit one pair of FAST and E pulses per bank across the four routed dots."""

import json
from pathlib import Path

from surfing.tile.trace import payload_sha256, read_raw

from . import fit_banks, tile_check, tile_vectors


def initial(variant=None):
    """Seed the first transient from the dot used to build this tile."""
    if variant is not None:
        design = json.loads((variant / "design.json").read_text())
        if "carry5.tar.xz" in design["sha256"]:
            return split_initial(variant)
    return dict(
        period_ps=1720, guard_ps=30, eval_width_ps=190,
        eval_ps=[1510, 2655], phases_ps=[1425, 2570], widths_ps=[1270, 810],
        stages=[
            dict(advance_ps=85, min_eval_ps=170, min_leaf_ps=1250,
                 x_late_ps=485, reset_late_ps=450),
            dict(advance_ps=85, min_eval_ps=170, min_leaf_ps=790,
                 x_late_ps=465, reset_late_ps=445),
        ],
        calibration=dict(method="lean2 seed for four shared roots"),
    )


def split_initial(variant):
    """Allow for the changes in data and clock delay from the dot to the tile."""
    route = json.loads((variant / "route/summary.json").read_text())
    return dict(
        period_ps=1700, guard_ps=30, eval_width_ps=180,
        eval_ps=[1635, 2615], phases_ps=[1550, 2510], widths_ps=[1310, 850],
        stages=[
            dict(advance_ps=85, min_eval_ps=160, min_leaf_ps=1290,
                 x_late_ps=470, reset_late_ps=390),
            dict(advance_ps=105, min_eval_ps=160, min_leaf_ps=830,
                 x_late_ps=470, reset_late_ps=390),
        ],
        calibration=dict(
            method="P24 dot training, fresh and challenge traces with per-relay STA shifts for the shared tile",
            route_sha256=route["sha256"], source="Single rail · Balanced split carry",
            source_period_ps=1270, corner="tt", step_ps=5, supply_v=1.8, temperature_c=25),
    )


def _fit(trial, target_ps, *, repair):
    """Intersect the measured data windows before choosing common root edges."""
    schedule_path = trial / "schedule.json"
    if "holdout" in trial.parts or "holdout" in schedule_path.resolve().parts:
        raise ValueError("holdout is reserved for replay")
    schedule = json.loads(schedule_path.read_text())
    stimuli = tile_vectors.stimuli()
    roles = ("training", "fresh", "challenge") if repair else ("training",)
    traces = {}
    banks = read_ps = None
    for role in roles:
        folder = trial / role
        if role != "training" and not folder.exists() and not folder.is_symlink():
            if role == "fresh" and (trial / "challenge").exists():
                raise ValueError("challenge requires the fresh burst")
            continue
        meta_path, raw = folder / "meta.json", folder / "trace.raw"
        if any("holdout" in path.resolve().parts for path in (meta_path, raw)):
            raise ValueError("holdout is reserved for replay")
        meta = json.loads(meta_path.read_text())
        words = [word for word, _ in stimuli[role]]
        launches = [meta["period_ps"] * i for i in range(1, len(words) + 1)]
        if meta["words"] != words or meta["launches_ps"] != launches:
            raise ValueError(f"unexpected {role} stimulus")
        fit_banks._validate_schedule(meta)
        if meta["schedule"] != schedule:
            raise ValueError(f"schedule mismatch in {role}")
        if (meta["corner"] != "tt" or meta["supply_v"] != 1.8
                or meta["temperature_c"] != 25 or not meta["route_sha256"]):
            raise ValueError(f"expected routed TT samples in {role}")
        keys = ("route_sha256", "corner", "step_ps", "supply_v", "temperature_c")
        if role == "training":
            source = {key: meta[key] for key in keys}
        elif any(meta[key] != source[key] for key in keys):
            raise ValueError(f"route or simulation mismatch in {role}")

        observed, audit = fit_banks._measure(
            meta, *read_raw(raw, meta["stop_ps"]), repair=repair,
            read_ps=read_ps, audit_fn=tile_check.audit)
        read_ps = audit["read_ps"]
        traces[role] = dict(samples_sha256=payload_sha256(raw), words=len(words),
                            errors=audit["errors"],
                            d_margins_ps=[bank.stage["measured_d_margin_ps"] for bank in observed])
        banks = observed if banks is None else [
            fit_banks._merge(a, b) for a, b in zip(banks, observed, strict=True)]

    plan, margins = fit_banks.solve(banks, schedule["eval_width_ps"], target_ps)
    plan["guard_ps"] = schedule["guard_ps"]
    plan["calibration"] = dict(
        method="tile midpoint D guard repair" if repair else "tile training trace",
        source=trial.name, traces=traces, **source, source_period_ps=schedule["period_ps"],
        projected_safety_ps=margins)
    return plan


def fit(folder, target_ps=None):
    """Fit the four dots together on the eight training launches."""
    folder = Path(folder)
    if folder.name != "training":
        raise ValueError("expected a training directory")
    return _fit(folder.parent, target_ps, repair=False)


def fit_repair(trial, target_ps=None):
    """Refit after D guard misses on training, fresh or challenge. Replay to qualify."""
    return _fit(Path(trial), target_ps, repair=True)
