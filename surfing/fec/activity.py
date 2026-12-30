"""Measure useful pulse coincidence and energy at the actual input and receiver pins."""

from bisect import bisect_left, bisect_right
from itertools import product

from surfing.compile import emit
from surfing.tile import trace

from .streams import require


def intervals(row, time, current):
    """Integrate I(VDD) at each rising root boundary, with a linear split within a step."""
    src = row["source"]
    roots = [src["rise_ps"] + j * src["period_ps"] for j in range(len(src["words"]))]
    energy = []
    t, old, area = time[0], current[0], 0
    for stop, new in zip(time[1:], current[1:], strict=True):
        if len(energy) < len(roots) and stop >= roots[len(energy)]:
            edge = roots[len(energy)]
            value = old + (new - old) * ((edge - t) / (stop - t))
            area += (old + value) * (edge - t) / 2
            energy.append(round(-area * row["supply_v"], 6))
            t, old, area = edge, value, 0
        area += (old + new) * (stop - t) / 2
        t, old = stop, new
    return [*energy, round(-area * row["supply_v"], 6)]


def stable(time, active, idle, vdd, rise, fall):
    """Find the longest run of actual samples with opposite rails above 90% and below 10%."""
    start = None
    best = (0, None, None)
    for j in range(bisect_left(time, rise), bisect_right(time, fall)):
        if active[j] >= 0.9 * vdd and idle[j] <= 0.1 * vdd:
            if start is None:
                start = time[j]
            if time[j] - start > best[0]:
                best = (time[j] - start, start, time[j])
        else:
            start = None
    if best[1] is None:
        return []
    return [round(best[1], 3), round(best[2], 3)]


def observe(graph, row, raw):
    require(trace.payload_sha256(raw) == row["samples_sha256"], "different ngspice payload")
    src = row["source"]
    time, volts = trace.read_raw(raw, src["stop_ps"])
    energy = intervals(row, time, volts["i(vdd)"])
    vdd = row["supply_v"]
    pairs = len(graph["inputs"]) + len(graph["nodes"])
    activity = []
    for i in range(pairs):
        pins = emit.pair(i)
        edges = {p: trace.edges(time, volts[p], vdd / 2) for p in pins}
        sequence = []
        for rise, width, value in trace.events(pins, edges):
            fall = round(rise + width, 3)
            a, b = pins if value else pins[::-1]
            span = stable(time, volts[a], volts[b], vdd, rise, fall)
            sequence.append([value, rise, fall, *span])
        activity.append(sequence)
    events = dict(interval_pj=energy, pairs=activity)
    if row["passed"]:
        events["ports"] = {
            f"out{i}": [trace.edges(time, volts[f"out{i}"], level*vdd) for level in (0.2, 0.8)]
            for i in range(len(graph["outputs"]))
        }
    return events


def visibility(row, events, pins):
    """Bound Q onset and settling at useful captures relative to the rising clock root."""
    src = row["source"]
    k = row["cycles"]
    changes = []
    for i in range(row["coverage"]["receivers"]):
        name = f"out{i}"
        states = pins["windows"][name]
        low, high = events["ports"][name]
        for j in range(k, k + row["useful"]):
            if states[j][0] == states[j-1][0]:
                continue
            root = src["rise_ps"] + src["period_ps"]*j
            old, new = states[j-1][2], states[j][1]
            key = "rise_ps" if states[j][0] else "fall_ps"
            start, end = (low, high) if states[j][0] else (high, low)
            a, b, c = ([t for t in edges[key] if old < t < new]
                       for edges in (start, pins["half"][name], end))
            require(len(a) == len(b) == len(c) == 1 and a[0] < b[0] < c[0],
                    "ambiguous registered port slew")
            changes.append((old-root, new-root, c[0]-a[0]))
    require(changes, "no useful registered transitions")
    return dict(changes=len(changes), onset_ps=round(min(x[0] for x in changes), 3),
                settled_ps=round(max(x[1] for x in changes), 3),
                slew_ps=[round(fn(x[2] for x in changes), 3) for fn in (min, max)])


def witness(earlier, later):
    best, match = 0, None
    for (a, b, old), (c, d, new) in product(earlier, later):
        lo, hi = max(a, c), min(b, d)
        if hi - lo > best:
            best = hi - lo
            match = dict(older=old, newer=new, shared_ps=[lo, hi])
    return dict(duration_ps=round(best, 3), witness=match)


def group(intervals, ids, name):
    """Keep only times shared by every pulse at a logic level, including the relays."""
    return max(intervals[i][0] for i in ids), min(intervals[i][1] for i in ids), name


def replay(graph, row, events, pins):
    """Check the whole train. Count useful launches only for energy and overlap."""
    energy, pairs = events["interval_pj"], events["pairs"]
    words = row["source"]["words"]
    useful, k, step = row["useful"], row["cycles"], row["step_ps"]
    require(len(energy) == len(words) + 1 and abs(sum(energy) - row["energy_pj"]) < len(energy)*1e-6,
            "inconsistent interval energy")
    occupied = energy[1 + k:1 + useful]
    require(len(occupied) == useful - k and occupied, "no occupied clock intervals")
    logic = [n["id"] for n in graph["nodes"]
             if n["op"] != "sbuf" and n["id"] not in graph["outputs"]]
    require(len(pairs) == len(graph["inputs"]) + len(graph["nodes"]), "incorrect pair count")
    layers = [(i, level) for i, level in enumerate(emit.levels(graph))
              if set(level).intersection(logic)]
    windows, transmitters, complete = [], [], []
    for j, word in enumerate(words):
        truth, _ = emit.evaluate(graph, word)
        intervals = {}
        for i, (seq, expected) in enumerate(zip(pairs, truth, strict=True)):
            require(len(seq) == len(words) and seq[j][0] == expected, "wrong pulse stream")
            require(len(seq[j]) == 5, f"no full-swing samples for pair {i}, launch {j}")
            bit, rise, fall, lo, hi = seq[j]
            require(rise <= lo < hi <= fall and (not j or seq[j-1][2] < rise), "bad pulse order")
            intervals[i] = (lo, hi, ("t" if bit else "n") + str(i))
        windows.append([intervals[i] for i in logic])
        transmitters.append([group(intervals, graph["inputs"], "all_tx")])
        complete.append([group(intervals, ids, f"level{i}") for i, ids in layers])

    rx = [(f"pin_xrx{i}_one", f"pin_xrx{i}_zero") for i in range(len(graph["outputs"]))]
    stream = [trace.events(pair, pins["half"]) for pair in rx]
    comparisons = []
    for j in range(1, useful):
        tx = [pairs[i][j][1] for i in graph["inputs"]]
        received = [seq[j-1][0] for seq in stream]
        first, last = (round(x - max(tx), 3) for x in (min(received), max(received)))
        measured = row["core"]["overlap"][j-1]
        require([min(tx), max(tx)] == measured["input_span_ps"]
                and first == measured["before_first_old_output_ps"]
                and last == measured["before_last_old_output_ps"], "different TX/RX crossings")
        comparisons.append(dict(new_launch=j, lead_first_ps=first, lead_last_ps=last,
                                internal=witness(windows[j-1], windows[j]),
                                levels=witness(complete[j-1], complete[j]),
                                launch=witness(windows[j-1], transmitters[j])))
    first = max(k, 4 if graph["name"] == "fec_pow15_wave" else 3)
    common = energy[1 + first:1 + useful]
    require(common, "no active interval shared with the conventional control")
    shortest = min(pulse[4] - pulse[3] for sequence in pairs for pulse in sequence)
    return dict(occupied_pj=round(sum(occupied) / len(occupied), 6), occupied_clocks=len(occupied),
                common_pj=round(sum(common) / len(common), 6), common_clocks=len(common),
                min_full_swing_ps=round(shortest, 3),
                energy_pj_per_useful=round(row["energy_pj"] / useful, 6),
                full_word_pairs=sum(w["lead_first_ps"] > 0 for w in comparisons),
                coincident_internal_pairs=sum(w["internal"]["duration_ps"] > 2*step
                                              for w in comparisons),
                coincident_level_pairs=sum(w["levels"]["duration_ps"] > 2*step
                                           for w in comparisons),
                coincident_launch_pairs=sum(w["launch"]["duration_ps"] > 2*step
                                            for w in comparisons),
                windows=comparisons)
