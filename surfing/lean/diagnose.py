"""Read recovery margins from the actual loaded waveforms of a connected graph."""

from bisect import bisect_left, bisect_right
from collections import Counter

from surfing.compact import run as compact
from surfing.optimized.assessment import three_words
from surfing.optimized.failure import diagnose
from surfing.review.phase import stored_edges
from surfing.tile import measure
from surfing.tile.trace import edges, events, read_raw


def data_gaps(d, t, v):
    """Measure the highest residual voltage of the two rails in the best reset sample."""
    supply = d["supply_v"]
    g = d["graph"]
    ops = {n["id"]: n["op"] for n in g["nodes"]}
    truth = [measure.expected(g, word) for word in d["source"]["words"]]
    worst, sequences, failed = {}, Counter(), Counter()
    records = {}
    for i in range(len(g["inputs"])+len(ops)):
        op = ops.get(i,"surf_tx4")
        pair = (f"t{i}", f"n{i}")
        traces = {pin:edges(t, v[pin], supply/2) for pin in pair}
        pulses = records[i] = events(pair, traces)
        if [p[2] for p in pulses] != [bits[i] for bits in truth]:
            sequences[op] += 1
            continue
        for j, (last, this) in enumerate(zip(pulses, pulses[1:]), 1):
            a, b = bisect_right(t, last[0]+last[1]), bisect_left(t, this[0])
            value, when = min(((max(v[pair[0]][k], v[pair[1]][k]), t[k]) for k in range(a, b)),
                              default=(supply, this[0]))
            if value >= .1*supply:
                failed[op] += 1
            if op not in worst or value > worst[op]["residual_v"]:
                worst[op] = dict(residual_v=value, time_ps=round(when,3), gate=i,
                                 launch=j, pair=list(pair), fall_ps=round(last[0]+last[1],3),
                                 next_rise_ps=this[0])
    for item in worst.values():
        item["residual_v"] = round(item["residual_v"], 6)
    return dict(worst_by_cell=worst, wrong_sequences=sequences, missed_reset=failed), records


def timing_windows(report, d, t, v, records, short):
    """The shortened false network can conduct as soon as one false input arrives."""
    supply = d["supply_v"]
    stages = report["levels"]
    spans = [([], []) for _ in stages]
    limits = {}
    for n in d["graph"]["nodes"]:
        i, op = n["id"], n["op"]
        delays, phases = spans[n["level"]]
        fast = edges(t, v[f"f{i}"], supply/2)
        for j, (rise, _, bit) in enumerate(records[i]):
            args = [records[a][j] for a in n["args"]]
            if op == "sand" and short and not bit:
                args = [min(p for p in args if not p[2])]
            elif op == "smaj":
                args = sorted(p for p in args if p[2] == bit)[:2]
            enable = max(p[0] for p in args)
            end = min(p[0]+p[1] for p in args)
            start, stop = fast["rise_ps"][j], fast["fall_ps"][j]
            delays.append(rise-enable)
            phases.append(enable-start)
            samples = dict(input_high=end-enable, with_fast=min(end,stop)-max(enable,start),
                           output_delay=rise-enable)
            earliest = limits.setdefault(op,{})
            for key, value in samples.items():
                if key not in earliest or value < earliest[key]["ps"]:
                    earliest[key] = dict(ps=round(value,3), gate=i, launch=j)
    for stage, (delays, phases) in zip(stages[1:], spans[1:], strict=True):
        stage.update(enable_minus_fast_ps=measure.span(phases), gate_delay_ps=measure.span(delays))
    report["limits"] = limits


def analyze(d, r, folder, cycles, short, shift=0):
    t, v = read_raw(folder/"trace.raw", d["source"]["stop_ps"])
    r["tx_timing"] = compact.transmitters(d, t, v, .5)
    r["tx_low"] = compact.transmitters(d, t, v, .1)
    r["output_timing"] = {f"f{n}": edges(t, v[f"f{n}"], d["supply_v"]/2)
                          for n in d["graph"]["outputs"]}
    r["input_margins"] = compact.ramp_guards(d, r["tx_low"], r["tx_timing"])
    guard = r["input_margins"]["tx_10pct"]
    r["launch_guard_passed"] = min(guard[k]["ps"] for k in ("ramp_end_to_rise","fall_to_next_ramp")) > 0
    r["data_gaps"], records = data_gaps(d, t, v)
    r["q_thresholds"] = {
        pin: {str(p): edges(t, v[pin], d["supply_v"]*p/100) for p in (10, 90)}
        for pin in d["pins"]["q"]}
    if r["passed"]:
        timing_windows(r, d, t, v, records, short)
        r["three_words"] = three_words(d, t, v)
        products = [n["id"] for n in d["graph"]["nodes"] if n["level"] == 1]
        product_rows = measure.transactions(products, records, len(d["source"]["words"]))
        r["product_overlap"] = measure.overlap(d["graph"], product_rows, r["outputs"], records)
        try:
            stored_edges(r, t, v)
        except ValueError as err:
            r.update(passed=False, failure=dict(kind="storage", reason=str(err), nodes=[]))
    if not r["passed"]:
        r["diagnostic"] = diagnose(d, folder, cycles=cycles, shift=shift)
    r["accepted"] = r["passed"] and r["launch_guard_passed"]
