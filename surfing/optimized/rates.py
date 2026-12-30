"""Run a fast shared-transmitter tile and compare read edges on one transient."""

import argparse
from bisect import bisect_left
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.optimized.archive import compact, demand
from surfing.optimized.assessment import assessments, three_words
from surfing.optimized.run import BUILD, HERE, circuit, graph_hash, simulate, stage_deck
from surfing.tile.measure import Reject, check_q, measure
from surfing.tile.trace import edges, read_raw
from graph import reference

# Additional time at 480 ps puts the read at the same absolute delay
# as the 520 ps case. Both use the existing asynchronous receivers.
READS = {("tt", 520): (3, 0), ("tt", 480): (3, 120),
         ("ff", 330): (3, 0), ("ss", 1600): (3, 0),
         ("tt", 460): (3, 230), ("tt", 450): (3, 225)}
CENTERED = {460: (41, 3, 230), 400: (70, 4, 0)}


def read_points(cycles, shift, period):
    points = {(2, 0), (cycles, 0), (cycles, shift)}
    if shift:
        points.add((cycles, period//2))
    if cycles == 4:
        points.update({(3, 0), (3, period//2)})
    return sorted(points)


def read_trial(d, time, signals, edges, cycles, shift):
    """Check every bit on both sides of each read. Preserve unsettled bits."""
    period = d["source"]["period_ps"]
    roots = edges["clk"]["rise_ps"]
    stamps = [r + cycles*period + shift for r in roots]
    expected = [reference(d["name"], word) for word in d["source"]["words"]]
    vdd = d["supply_v"]
    row = dict(cycles=cycles, shift_ps=shift, passed=False)
    try:
        row["q"] = check_q(time, signals, edges, d["pins"], expected, stamps, vdd)
    except Reject as err:
        row["failure"] = err.failure
        row["samples"] = []
        for stamp, want in zip(stamps, expected, strict=True):
            pos = bisect_left(time, stamp)
            demand(0 < pos < len(time), "capture outside transient")
            high = uncertain = 0
            for bit, pin in enumerate(d["pins"]["q"]):
                values = signals[pin][pos-1:pos+1]
                if min(values) >= .9*vdd:
                    high |= 1 << bit
                elif max(values) > .1*vdd:
                    uncertain |= 1 << bit
            row["samples"].append(dict(time_ps=stamp, expected=want, high_mask=high,
                                       unsettled_mask=uncertain, wrong_mask=(high ^ want) & ~uncertain))
    else:
        row["passed"] = True
    return row


def analyze(d, dest, cycles, shift):
    try:
        report = measure(d, dest, check_storage=False)
    except Reject as err:
        report = err.report
    report.update(variant="fanout", taper=True, graph_sha256=graph_hash(d["graph"]),
                  capture_cycles=cycles, capture_shift_ps=shift)
    if "data_offset_ps" in d:
        report["data_offset_ps"] = d["data_offset_ps"]
    if "failure" in report:
        return report
    time, signals = read_raw(dest / "trace.raw", d["source"]["stop_ps"])
    schedules = read_points(cycles, shift, d["source"]["period_ps"])
    trials = [read_trial(d, time, signals, report["edges"], c, s) for c, s in schedules]
    selected, = [t for t in trials if (t["cycles"], t["shift_ps"]) == (cycles, shift)]
    report.update(read_trials=trials, assessment=assessments(d, time, signals))
    if d["corner"] == "tt" and d["source"]["period_ps"] <= 460:
        report["tx_timing"] = {pin: edges(time, signals[pin], d["supply_v"]/2)
                               for pin in d["pins"]["leaves"][0]}
        report["three_words"] = three_words(d, time, signals)
    if "data_offset_ps" in d:
        from surfing.compact.run import ramp_guards, transmitters
        report["tx_low"] = transmitters(d, time, signals, .1)
        report["input_margins"] = ramp_guards(d, report["tx_low"], report["tx_timing"])
    if selected["passed"]:
        report["q"] = selected.pop("q")
    else:
        report["failure"] = selected["failure"]
    return report


def dump(path, data, *, small=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, allow_nan=False, **({"separators": (",", ":")} if small else {"indent": 2}))
    path.write_text(text + "\n")


def run(corner, period, *, remeasure=False, save=False, centered=False, directed=False):
    d = circuit("tile", "fanout", corner, period=period, wn=1.15, taper=True)
    label = f"{period}ps"
    if centered:
        from surfing.compact.design import drive
        demand(corner == "tt" and period in CENTERED, "unsupported data centering")
        offset, cycles, shift = CENTERED[period]
        d = drive(d, offset)
        label += f"_d{offset}"
    else:
        cycles, shift = READS[corner, period]
    if directed:
        from surfing.optimized import stress
        demand((corner, period, centered) == ("tt", 400, True), "stress train uses centered TT 400")
        d = stress.circuit()
        label += "_stress"
    dest = BUILD / "rates" / corner / label
    if not (remeasure or save):
        stage_deck(d, dest)
        simulate(dest)
    report = analyze(d, dest, cycles, shift)
    if directed:
        report["directed_indices"] = list(stress.INDICES)
    passed = "failure" not in report
    good, bad = dest / "results.json", dest / "failure.json"
    source = good if passed else bad
    if save:
        demand(report == json.loads(source.read_bytes()), "trace measurements changed")
        path = HERE / "rates" / f"fanout_{corner}_tile_taper_wn1.15_{label}.json"
        trace = HERE / "traces" / path.name
        summary = compact(deepcopy(report), d, dest)
        dump(trace, report, small=True)
        summary["trace_sha256"] = sha256(trace.read_bytes()).hexdigest()
        dump(path, summary)
        print(path)
    else:
        (bad if passed else good).unlink(missing_ok=True)
        dump(source, report)
    if not passed:
        raise SystemExit(f"FAIL {report['failure']}: {source}")
    print(f"PASS {corner} {period} ps, {cycles} cycles + {shift} ps, {len(report['q'])} stored words")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("period", type=int)
    parser.add_argument("--corner", default="tt")
    parser.add_argument("--centered", action="store_true", help="apply the measured input offset")
    parser.add_argument("--directed", action="store_true", help="test the first and worst fitted warning")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--remeasure", action="store_true")
    modes.add_argument("--save", action="store_true", help="recheck and archive an existing run")
    run(**vars(parser.parse_args()))
