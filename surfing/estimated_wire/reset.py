"""Check paired dual-rail reset troughs against a faster standalone dot."""

import json
from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from itertools import pairwise
from pathlib import Path

from surfing.compact_rc.deck import BUILD
from surfing.compact_rc.dot import dot_design
from surfing.extracted.check import gate_inputs
from surfing.tile.run import rail
from surfing.tile.trace import edges, events, payload_sha256, read_raw

from .run import PERIODS, TRIAL, WORK, prepare


def troughs(t, v, terminals):
    marks = {pin: edges(t, v[pin], 0.9) for pin in terminals}
    pulses = events(terminals, marks)
    if len(pulses) != 6:
        raise ValueError(f"incomplete sequence {terminals}")
    rows = []
    for (start, width, _), (end, _, _) in pairwise(pulses):
        stop = round(start + width, 3)
        indices = range(bisect_right(t, stop), bisect_left(t, end))
        low, j = min((max(v[p][j] for p in terminals), j) for j in indices)
        rows.append(dict(volts=round(low, 6), time_ps=round(t[j], 3), gap_ps=round(end - stop, 3)))
    return rows


def observations(d, folder):
    r = json.loads((folder / "results.json").read_bytes())
    if (
        payload_sha256(folder / "trace.raw") != r["samples_sha256"]
        or (folder / "run.sp").read_text() != d["deck"]
    ):
        raise ValueError(f"stale waveforms {folder}")
    t, v = read_raw(folder / "trace.raw", d["source"]["stop_ps"])
    if d["supply_v"] != 1.8 or len(d["source"]["words"]) != 6:
        raise ValueError("requires six TT launches")
    groups = {
        f"gate{i}": rail(i) for i in [*d["graph"]["inputs"], *(n["id"] for n in d["graph"]["nodes"])]
    }
    for n in d["graph"]["nodes"]:
        for _, pins in gate_inputs(n):
            groups[pins[0]] = pins
    for i in range(10):
        groups[f"rx{i}"] = [f"pin_xrx{i}_{side}" for side in ("one", "zero")]
    return {
        (name, j): row for name, pins in groups.items() for j, row in enumerate(troughs(t, v, pins), 1)
    }


def worst(points):
    label, j = pin = max(points, key=lambda key: points[key]["volts"])
    return dict(pair=label, launch=j, **points[pin])


def safety(training):
    """Keep the largest one-sided error, including non-limiting pairs."""
    candidates = []
    for period, (estimate, actual) in training.items():
        if estimate.keys() != actual.keys():
            raise ValueError("incompatible terminal identifiers")
        for pin in actual:
            delta = round(actual[pin]["volts"] - estimate[pin]["volts"], 6)
            candidates.append((delta, period, *pin, estimate[pin]["volts"], actual[pin]["volts"]))
    delta, period, pair, j, est, actual = max(candidates)
    return dict(
        allowance_v=max(0, delta),
        period_ps=period,
        pair=pair,
        launch=j,
        estimated_v=est,
        actual_v=actual,
        observations=len(candidates),
    )


def study(work, include_actual=True):
    rows = {}
    for period in PERIODS:
        rows[period] = (
            observations(prepare("placed", period), work / f"placed{period}"),
            observations(
                dot_design(TRIAL, period, 70, (), coupled=True), BUILD / f"tight{period}_coupled"
            ),
        )
    bound = safety(rows)
    prediction = observations(prepare("placed", 560), work / "placed560")
    limiting = worst(prediction)
    guarded = round(limiting["volts"] + bound["allowance_v"], 6)
    report = dict(
        calibration=bound, raw_worst=limiting, adjusted_v=guarded, screen_warning=guarded >= 0.18
    )
    if include_actual:
        actual = observations(dot_design(TRIAL, 560, 70, (), coupled=True), work / "coupled560")
        report.update(
            actual_worst=worst(actual),
            actual_misses=sum(v["volts"] >= 0.18 for v in actual.values()),
            optimistic_error=safety({560: (prediction, actual)}),
        )
    return report


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--work", type=Path, default=WORK)
    p.add_argument("--predict", action="store_true")
    args = p.parse_args()
    print(json.dumps(study(args.work, not args.predict), indent=2))
