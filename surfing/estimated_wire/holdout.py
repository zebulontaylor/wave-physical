"""Remeasure the faster run or a different placement with the frozen models."""

import json
from argparse import ArgumentParser
from pathlib import Path

from .compare import collect, score
from .reset import observations, safety, study, worst
from .run import HERE, TRIAL, WORK, design, prepare


def compare(work, period, matched, save):
    alt = matched is not None
    plan = json.loads((HERE / ("matched_plan.json" if alt else "stress_plan.json")).read_bytes())
    if alt:
        plan = plan[str(period)]
    trial = TRIAL.with_name("dot4_matched") if alt else TRIAL
    estimate = prepare("placed", period, trial)
    if estimate["annotation"] != plan["annotation"] or estimate["source"] != plan["source"]:
        raise ValueError("estimate must use the same placement, source and prediction")
    actual = matched / f"matched{period}_coupled" if alt else work / "coupled560"
    forecasts = dict(runs={f"placed{period}": plan})
    data = collect(
        period,
        work / "matched" if alt else work,
        forecasts,
        trial=trial,
        modes=("placed",),
        actual_dir=actual,
    )
    stem = f"matched{period}" if alt else "stress"
    record = score(data, design(trial)[0]["graph"])
    if not alt:
        record["reset"] = study(work)
    else:
        from surfing.compact_rc.dot import dot_design
        from surfing.pre_rc import estimate as placement
        from surfing.pre_rc import guide

        prediction = observations(estimate, work / "matched" / f"placed{period}")
        reference = observations(dot_design(trial, period, 70, (), coupled=True), actual)
        calibration = json.loads((HERE / "stress_results.json").read_bytes())["reset"]["calibration"]
        upper = round(worst(prediction)["volts"] + calibration["allowance_v"], 6)
        selected = {}
        # Keep the gap before launch 3 even if the limiting pair changes.
        taps = design(trial)[1]["cells"]["xg149"][1]
        extracted = json.loads((trial / "rc.json").read_bytes())
        placed, guided = placement.predict(trial)["rc"], guide.predict(trial)["rc"]
        for n in (taps["yf"], taps["fast"]):
            selected[n] = [round(model[n]["cap_ff"], 6) for model in (placed, guided, extracted)]
        record["reset"] = dict(
            raw_worst=worst(prediction),
            actual_worst=worst(reference),
            calibration=calibration,
            adjusted_v=upper,
            screen_warning=upper >= 0.18,
            optimistic_error=safety({period: (prediction, reference)}),
            gate149_before_launch3=dict(
                estimated=prediction["gate149", 3],
                actual=reference["gate149", 3],
                placed_guide_actual_ff=selected,
            ),
        )
    for path, value in ((HERE / f"{stem}_edges.json", data), (HERE / f"{stem}_results.json", record)):
        if save:
            opts = dict(separators=(",", ":")) if value is data else dict(indent=2)
            path.write_text(json.dumps(value, allow_nan=False, **opts) + "\n")
        elif value != json.loads(path.read_bytes()):
            raise ValueError(f"changed evidence in {path.name}")
    print(
        stem,
        [
            (key, row["verdict"], row["errors"], row["q_ps"])
            for key, row in record.items()
            if key != "reset"
        ],
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, default=WORK)
    p.add_argument("--matched", type=Path, help="directory containing both matched coupled runs")
    p.add_argument("--save", action="store_true")
    args = p.parse_args()
    for t in (600, 560) if args.matched else (560,):
        compare(args.work, t, args.matched, args.save)
