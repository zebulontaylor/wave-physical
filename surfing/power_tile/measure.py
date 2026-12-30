"""Validate a whole registered bus and project periods from actual flop D transitions."""

import json
from math import ceil, floor

from surfing.compile_io import schedule
from surfing.extracted.check import reads
from surfing.readout import connected, liberty, registered, replay
from surfing.tile.measure import span


def capture(d, events, cycles):
    rd = registered.readout(d)

    def slews(pins):
        return span([v for pin in pins for v in events["slew_ps"][pin]])

    limits = liberty.capture(slews(rd["pins"]["q"]), slews(rd["capture_clocks"]))
    return connected.read_bank(
        dict(rd, capture_budget=limits),
        events,
        bits=len(rd["capture_q"]),
        drain=cycles,
        useful=len(rd["source"]["words"]) - connected.DRAIN,
    )


def propose(measured):
    """Choose the shortest registered latency with both setup and hold bounds.

    A transition belonging to word j must occur after the previous capture
    on edge j+k-1 and settle before edge j+k. Keep the same high pulse
    shape and split the available period range equally on a 5 ps grid.
    """
    budget = liberty.capture(measured["data_slew"], measured["clock_slew"])
    bounds = []
    for k in (2, 3):
        lo = ceil((measured["end"][0] + budget["setup"]) / k)
        hi = floor((measured["start"][0] - budget["hold"]) / (k - 1))
        bounds.append(dict(cycles=k, low_ps=lo, high_ps=hi))
    options = [row for row in bounds if row["low_ps"] <= row["high_ps"]]
    setting = None
    if options:
        choice = options[0]
        period = 5 * round((choice["low_ps"] + choice["high_ps"]) / 10)
        if choice["low_ps"] <= period <= choice["high_ps"]:
            setting = dict(cycles=choice["cycles"], period_ps=period)
    return dict(transition_bounds=measured, budgets_ps=budget, ranges=bounds, proposed=setting)


def read(d, row, work, t, s, cycles):
    """Reevaluate only the banking policy. Keep all pulse and launch vetoes."""
    rd = registered.readout(d)
    errors = row["errors"]
    errors.pop("capture", None)
    row.pop("port_reads", None)
    row.pop("output", None)
    row.pop("events_sha256", None)
    src = d["source"]
    useful = len(src["words"]) - connected.DRAIN
    row.update(cycles=cycles, useful=useful)
    expected = [connected.run.graph.reference(d["name"], w) for w in src["words"]]
    roots = replay.roots(d)[:useful]
    delay = cycles * src["period_ps"] + rd["read_delay_ps"]
    ports = d["capture_q"]
    samples = [
        reads(t, s, ports, [r + delay + shift for r in roots], expected[:useful], registered.VDD)
        for shift in (-20, 0, 20)
    ]
    bands = registered.wire.common_reads(t, s, ports, expected[:useful], roots, registered.VDD)
    row["ports"] = dict(samples=samples, common_ps=[span(x) for x in bands], read_ps=delay, guard_ps=20)
    if any(r["bad_bits"] for frame in samples for r in frame) or not any(
        a <= delay - 20 and b >= delay + 20 for a, b in bands
    ):
        errors["read"] = "no common +/-20 ps registered word"
    try:
        events = connected.observations(rd, t, s)
        payload = (json.dumps(events, separators=(",", ":"), allow_nan=False) + "\n").encode()
        (work / "pins.json").write_bytes(payload)
        row["events_sha256"] = replay.digest(payload)
        row["clock"] = registered.diagnostics(rd, events)
        row["output"] = capture(d, events, cycles)
        bad = registered.capture_failure(row["output"])
        if bad:
            errors["capture"] = bad
    except ValueError as exc:
        errors["capture"] = str(exc)
    if d["name"] == "dot4":
        screen = dict(d, expected=expected, useful=useful, annotation=dict(d["annotation"], ideal=False))
        try:
            row["projection"] = propose(schedule.samples(screen, t, s))
        except ValueError as exc:
            row["projection"] = dict(failure=str(exc))
    row["passed"] = not errors
