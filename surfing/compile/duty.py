"""Rank root pulse widths and held-input phases before transistor replay.

Keep the measured delays relative to the root edges that trigger them.
The local shaper combines the current edge and a delayed inverted copy.
These first-order projections cannot certify voltage swing, pulse propagation
or storage. Only the source limits checked by the emitter reject a candidate.
"""

from functools import lru_cache
import json
from pathlib import Path

EVIDENCE = Path(__file__).with_name("evidence")


@lru_cache(maxsize=3)
def _training(corner):
    """Use only the two pre-route training bursts, never a holdout or route."""
    rows = []
    for block in ("add8_wave", "small_hd_wave"):
        row = json.loads((EVIDENCE / f"{block}_{corner}.json").read_bytes())
        if row["corner"] != corner or row["verdict"] != "pass" or row["errors"]:
            raise ValueError("Expected a passing same-corner training measurement")
        rows.append(row)
    return tuple(rows)


def _project(row, period, high, offset):
    src = row["source"]
    old_period = src["period_ps"]
    dt = period - old_period
    old_high = src.get("high_ps", old_period/2)
    dh = high - old_high
    dl = dt - dh
    shift = offset - row["data_offset_ps"]
    launch = row["launch"]
    window = row["inputs_at_half_supply"]
    # For fixed shaper delay d, the ideal AND window is bounded by
    # max(0,d-low) and min(high,d). Use the widest measured tap as a
    # proxy for d when estimating how much earlier a rise can occur.
    widest = row["quality"]["taps"]["width_ps"][1]
    earlier = min(max(0, dl), max(0, widest-(old_period-old_high)))
    narrower = min(0, dh) + min(0, dl)
    less_gap = dt - max(0, dh) - earlier
    margins = dict(setup=launch["min_setup_ps"]-shift-earlier,
                   hold=launch["min_hold_ps"]+shift+dt-max(0, dh),
                   overlap=window["overlap"]["ps"]+narrower,
                   gap=window["gap"]["ps"]+less_gap)
    for family, quality in row["quality"].items():
        shortest, longest = quality["width_ps"]
        margins[f"{family}_high"] = shortest + narrower
        margins[f"{family}_low"] = old_period - longest + less_gap
    return margins


def screen(corner, period_ps, high_ps, offset_ps, *, references=None):
    """Predict pulse and input margins in ps using matching compiler reports.

    A positive offset delays D relative to the root. Pass high_ps=None for
    the emitter's default half-period width. Callers may provide a tuple of
    passing same-corner reports, for example routed runs for one graph.
    """
    if (corner not in ("tt", "ff", "ss") or type(period_ps) is not int or period_ps < 240
            or type(offset_ps) is not int or 2*abs(offset_ps) >= period_ps
            or (high_ps is not None and
                (type(high_ps) is not int or not 30 < high_ps < period_ps-30))):
        return dict(prediction="fail", impossible=True, reason="outside emitter source limits")
    high = period_ps/2 if high_ps is None else high_ps
    rows = _training(corner) if references is None else tuple(references)
    if (not rows or any(r["corner"] != corner or r["verdict"] != "pass" or r["errors"]
                        or r["launch"]["min_hold_ps"] is None
                        or r["launch"]["min_setup_ps"] is None
                        or not all(r["inputs_at_half_supply"].get(k) for k in ("gap", "overlap"))
                        for r in rows)):
        return dict(prediction="unknown", impossible=False,
                    reason="need passing same-corner reports with input transitions and gate gaps")
    margins = {}
    for row in rows:
        for key, value in _project(row, period_ps, high, offset_ps).items():
            margins[key] = round(min(margins.get(key, value), value), 3)
    limit = min(margins, key=margins.get)
    longest = max(row["quality"]["taps"]["width_ps"][1] for row in rows)
    headroom = round(min(high, period_ps-high)-longest, 3)
    prediction = "pass" if margins[limit] > 0 else "fail"
    reason = f"projected minimum {limit} {margins[limit]:g} ps"
    if prediction == "pass" and headroom < 0:
        prediction = "unknown"
        reason = "shorter root phase below measured maximum tap width"
    return dict(prediction=prediction, impossible=False, reason=reason, tap_headroom_ps=headroom,
                margins_ps=margins, limiting=limit, min_margin_ps=margins[limit],
                references=[row["name"] for row in rows])


def defaults(corner):
    """Try half duty and plus or minus one eighth of the reference period.

    Keep widths with positive projected margins at the reference setting.
    Center the second D phase between worst setup and hold over those widths.
    """
    if corner not in ("tt", "ff", "ss"):
        raise ValueError("Expected tt, ff or ss")
    source = _training(corner)[0]
    period, offset = source["source"]["period_ps"], source["data_offset_ps"]
    choices = {}
    for duty in (500, 375, 625):
        result = screen(corner, period, round(period*duty/1000), offset)
        if result["min_margin_ps"] > 0:
            choices[duty] = result["margins_ps"]
    setup = min(m["setup"] for m in choices.values())
    hold = min(m["hold"] for m in choices.values())
    center = 10*round((offset+(setup-hold)/2)/10)
    return dict(duty_permille=list(choices), offset_ps=list(dict.fromkeys((offset, center))))
