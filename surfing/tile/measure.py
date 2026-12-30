"""Check pulsed logic and stored values against independent input words."""

from bisect import bisect_left, bisect_right
from hashlib import sha256
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "wave-array/surfing"))

import graph
from surfing.tile.shifts import verify
from surfing.tile.trace import read_raw, edges, events, rising, widths, payload_sha256


class Reject(ValueError):
    """A complete transient has a failing measurement on the named nodes."""

    def __init__(self, kind, reason, *nodes):
        super().__init__(reason)
        self.failure = dict(kind=kind, reason=reason, nodes=list(nodes))
        self.report = None


def span(values):
    return [round(min(values), 3), round(max(values), 3)]


def expected(g, word):
    """One truth value at every gate output for the given launch."""
    bits = [word >> i & 1 for i in g.get("input_bits", g["inputs"])]
    for node in g["nodes"]:
        args = [bits[j] for j in node["args"]]
        op = node["op"]
        if op == "sbuf":
            bit = args[0]
        elif op == "sand":
            bit = args[0] & args[1]
        elif op == "sxor":
            bit = args[0] ^ args[1]
        elif op == "sxor3":
            bit = args[0] ^ args[1] ^ args[2]
        elif op == "smaj":
            bit = int(sum(args) >= 2)
        else:
            raise ValueError(f"unhandled operation {op}")
        bits.append(bit)
    return bits


def transactions(ids, data, count):
    rows = []
    for j in range(count):
        packet = [data[i][j] for i in ids]
        word = sum(e[2] << k for k, e in enumerate(packet))
        rows.append(dict(word=word, rise_ps=[e[0] for e in packet],
                         width_ps=[e[1] for e in packet]))
    return rows


def check_pair(pair, pulses, signals, time, vdd):
    """Bound the quiet rail and require both rails low between events."""
    inactive = 0
    previous = 0
    gap = float("inf")
    one, zero = (signals[pin] for pin in pair)
    for t, width, bit in pulses:
        begin = bisect_left(time, t)
        end = bisect_right(time, t+width)
        if (begin >= end or not any(max(one[j], zero[j]) < .1*vdd
                                   for j in range(previous, begin))):
            raise Reject("reset", f"no return to zero on {pair} before {t} ps", *pair)
        if previous:
            gap = min(gap, t-last_fall)
        inactive = max(inactive, max((zero if bit else one)[begin:end]))
        last_fall = t+width
        previous = end
    if inactive >= .5*vdd:
        raise Reject("reset", f"overlapping rails on {pair}", *pair)
    return inactive, gap


def check_q(time, signals, traces, pins, results, sample, vdd):
    """Measure the sampled 10/90% aperture around each designated read."""
    q = pins["q"]
    samples = []
    for j, (stamp, word) in enumerate(zip(sample, results, strict=True)):
        lower, upper = 0, time[-1]
        k = bisect_left(time, stamp)
        for bit, node in enumerate(q):
            flag = word >> bit & 1
            volts = signals[node]
            left = k-1
            right = k
            def valid(v):
                return v >= .9*vdd if flag else v <= .1*vdd
            while left >= 0 and valid(volts[left]):
                left -= 1
            while right < len(time) and valid(volts[right]):
                right += 1
            if left == k-1 or right == k:
                raise Reject("storage", f"{node} wrong at read {j}, {stamp} ps", node)
            lower = max(lower, time[left+1])
            upper = min(upper, time[right-1])
        samples.append(dict(time_ps=stamp, word=word, stable_ps=span([lower, upper])))
    for bit, node in enumerate(q):
        previous = 0
        want = {"rise_ps": [], "fall_ps": []}
        for j, word in enumerate(results):
            value = word >> bit & 1
            if value != previous:
                want["rise_ps" if value else "fall_ps"].append(j)
            previous = value
        events_in = events(pins["outputs"][bit], traces)
        for key, indices in want.items():
            if len(indices) != len(traces[node][key]):
                raise Reject("storage", f"wrong {key} count on {node}", node)
            for j, t in zip(indices, traces[node][key], strict=True):
                if not events_in[j][0] < t < sample[j]:
                    raise Reject("storage", f"{node} unmapped {key} at {t}", node)
    return samples



def overlap(g, inputs, outputs, data):
    """Count old-wave gates still high throughout the next launch's rise span."""
    result = []
    for j, launch in enumerate(inputs[1:]):
        low, high = span(launch["rise_ps"])
        live = []
        pending = arithmetic = 0
        for node in g["nodes"]:
            i = node["id"]
            start, width, value = data[i][j]
            if start > high and node["op"] != "sbuf":
                pending += 1
            if start < low and start+width > high:
                if node["op"] != "sbuf":
                    arithmetic += 1
                live.append((min(low-start, start+width-high), i, start, width, value))
        lead = round(min(outputs[j]["rise_ps"])-high, 3)
        row = dict(new_launch=j+1, input_span_ps=[low, high], old_gates_high=len(live),
                   before_first_old_output_ps=lead,
                   before_last_old_output_ps=round(max(outputs[j]["rise_ps"])-high, 3),
                   old_arithmetic_high=arithmetic, old_arithmetic_pending=pending)
        if live:
            _, i, start, width, value = max(live)
            row.update(witness=dict(pin=("t" if value else "n")+str(i), rise_ps=start,
                                    fall_ps=round(start+width, 3)))
        result.append(row)
    return result


def gate_phases(g, data, traces, stats):
    """Relate the enabling input event to the pulse at that gate."""
    for stage in stats[1:]:
        phases, delays = [], []
        for node in g["nodes"]:
            if node["level"] != stage["level"]:
                continue
            i = node["id"]
            for j, (out, width, value) in enumerate(data[i]):
                args = [data[x][j] for x in node["args"]]
                if node["op"] == "smaj":
                    enable = sorted(t for t, _, bit in args if bit == value)[1]
                else:
                    enable = max(t for t, _, _ in args)
                phases.append(enable-rising(traces[f"f{i}"])[j])
                delays.append(out-enable)
        stage.update(enable_minus_fast_ps=span(phases), gate_delay_ps=span(delays))


def diagnose(d, time, signals, traces, failure, archive):
    """Retain the fan-in and receiver evidence for a missing data event."""
    if failure["kind"] != "rail":
        return
    i = int(failure["nodes"][0][1:])
    gate = next((n for n in d["graph"]["nodes"] if n["id"] == i), None)
    if gate is None:
        return
    keys = [(f"t{x}", f"n{x}") for x in gate["args"]]
    fast = f"f{i}"
    for key in [fast, *(pin for pair in keys for pin in pair)]:
        archive[key] = traces[key]
    words = d["source"]["words"]
    period = d["source"]["period_ps"]
    inputs = [events(pair, traces) for pair in keys]
    if gate["op"] == "sxor" and all(len(row) == len(words) for row in inputs):
        failure["input_overlap_ps"] = [
            round(min(a+w, b+v)-max(a, b), 3)
            for (a, w, _), (b, v, _) in zip(*inputs, strict=True)]
    centers = rising(traces[fast])
    failure["peak_v"] = {
        pin: [round(max(signals[pin][bisect_left(time,t-period/2):bisect_left(time,t+period/2)]), 5)
              for t in centers] for pin in failure["nodes"]}
    failure["expected_words"] = [graph.reference(d["name"], w) for w in words]
    failure["stored_words"] = []
    for edge in rising(traces["clk"]):
        stamp = edge+2*period
        k = bisect_left(time, stamp)
        if not 0 < k < len(time):
            return
        stored = 0
        for j, pin in enumerate(d["pins"]["q"]):
            pair = signals[pin][k-1:k+1]
            if min(pair) >= .9*d["supply_v"]:
                stored |= 1 << j
            elif max(pair) > .1*d["supply_v"]:
                stored = None
                break
        failure["stored_words"].append(stored)


def measure(d, dest, *, check_storage=True):
    """Check pulsed data. Synchronous benches can check their own capture edges."""
    name, source, pins = d["name"], d["source"], d["pins"]
    vdd = d["supply_v"]
    if (dest / "run.sp").read_text() != d["deck"]:
        raise ValueError("deck differs from the supplied design")
    log = (dest / "run.log").read_text()
    verify(d, log)
    path = dest / "trace.raw"
    time, signals = read_raw(path, source["stop_ps"])
    energy = None
    if d["energy"]:
        current = signals.pop("i(vdd)")
        energy = round(-vdd * sum((t1-t0)*(i0+i1)/2 for t0,t1,i0,i1 in
                                  zip(time, time[1:], current, current[1:])), 6)
    traces = {node:edges(time, voltage, vdd/2) for node, voltage in signals.items()}
    archive = ["clk", *(t for row in pins["spines"] for t in row), *pins["q"],
               *(v for rail in pins["inputs"]+pins["outputs"] for v in rail)]
    archive.extend(d.get("probes", []))
    base = dict(variation=d.get("variation"), name=name, source=source, pins=pins,
                edges={node: traces[node] for node in archive},
                deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                includes_sha256={p.name:sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(dest.glob("*.spice"))},
                samples_sha256=payload_sha256(path),
                step_ps=d["step_ps"], supply_v=vdd, temperature_c=d["temperature_c"],
                assist=d["assist"], balance_ff=d["balance_ff"], by_output=d["by_output"],
                spine_wn_um=d["wn"], sized=d["sized"], tapered=d["tapered"],
                supply_energy_pj=energy,
                ngspice=re.search(r"(ngspice-\S+) done", log)[1], samples=len(time))
    try:
        return dict(base, **check(d, time, signals, traces, check_storage))
    except Reject as err:
        base["timing"] = dict(corner=d["corner"], period_ps=source["period_ps"])
        base["failure"] = err.failure
        for node in err.failure["nodes"]:
            base["edges"][node] = dict(traces[node], start_v=signals[node][0],
                                       end_v=signals[node][-1])
        diagnose(d, time, signals, traces, err.failure, base["edges"])
        err.report = base
        raise


def check(d, time, signals, traces, check_storage):
    name, source, pins = d["name"], d["source"], d["pins"]
    words, period = source["words"], source["period_ps"]
    vdd, g = d["supply_v"], d["graph"]
    roots = rising(traces["clk"])
    if roots != [source["rise_ps"] + i*period for i in range(len(words))]:
        raise ValueError("root clock disagrees with input schedule")
    spines = [t for s in pins["spines"] for t in s]
    leaves = [node for level in pins["leaves"] for node in level]
    for node in ["clk", *spines, *leaves]:
        if len(rising(traces[node])) != len(words):
            raise Reject("count", f"{node} has wrong pulse count", node)
    static = set(d.get("static", ()))
    total = len(g["inputs"])+len(g["nodes"])
    if static.intersection(["clk", *spines, *leaves, *(f"t{i}" for i in range(total)),
                           *(f"n{i}" for i in range(total))]):
        raise ValueError("pulse endpoint listed as a static pin")
    for node, record in traces.items():
        if node in pins["q"] or node in static:
            continue
        if (signals[node][0] > .1*vdd or signals[node][-1] > .1*vdd
                or len(record["rise_ps"]) != len(record["fall_ps"])
                or min(record["peak_v"], default=vdd) < .9*vdd
                or min(widths(record), default=1) <= 0):
            raise Reject("pulse", f"{node} runt or incomplete pulse", node)
    truth = [expected(g, w) for w in words]
    results = [graph.reference(name, w) for w in words]
    data, stats = {}, []
    tx_pin = {i: f"f{ids[0]}" for ids in d["groups"] for i in ids}
    for j, level in enumerate(pins["leaves"]):
        offsets, phases, durations, timing, fast = [], [], [], [], []
        quiet, gaps, peaks = [], [], []
        active = tx_pin.items() if j == 0 else ((int(n[1:]), n) for n in level)
        for i, node in active:
            pulses = data[i] = events((f"t{i}", f"n{i}"), traces)
            if [e[2] for e in pulses] != [bits[i] for bits in truth]:
                raise Reject("rail", f"wrong rail sequence at {i}", f"t{i}", f"n{i}")
            peaks.extend(traces[f"t{i}"]["peak_v"]+traces[f"n{i}"]["peak_v"])
            peak, gap = check_pair((f"t{i}", f"n{i}"), pulses, signals, time, vdd)
            quiet.append(peak)
            gaps.append(gap)
            for k, (t, width, bit) in enumerate(pulses):
                leaf = rising(traces[node])[k]
                if abs(t-leaf) > period/2:
                    raise Reject("phase", f"misaligned rail {i} at {t} for {leaf}",
                                 f"t{i}", f"n{i}", node)
                offsets.append(t-roots[k])
                phases.append(t-leaf)
                durations.append(width)
                timing.append(leaf-roots[k])
                fast.append(widths(traces[node])[k])
        stats.append(dict(level=j, count=len(level), data_delay_ps=span(offsets),
                          data_width_ps=span(durations), fast_delay_ps=span(timing),
                          fast_width_ps=span(fast), data_minus_fast_ps=span(phases),
                          min_fast_peak_v=min(min(traces[n]["peak_v"]) for n in level),
                          min_data_peak_v=min(peaks),
                          max_inactive_v=round(max(quiet), 5),
                          min_low_gap_ps=round(min(gaps), 3) if len(words) > 1 else None))
    gate_phases(g, data, traces, stats)
    inputs = transactions([ids[0] for ids in d["groups"]], data, len(words))
    outputs = transactions(g["outputs"], data, len(words))
    if [x["word"] for x in inputs] != words or [x["word"] for x in outputs] != results:
        raise ValueError("input or arithmetic mismatch")
    physical = transactions(g["inputs"], data, len(words))
    waves = overlap(g, physical, outputs, data)
    q = None
    if check_storage:
        q = check_q(time, signals, traces, pins, results, [t + 2*period for t in roots], vdd)
    first = [traces[level[0]] for level in pins["leaves"][1:]]
    timing = dict(corner=d["corner"], period_ps=period, pulses=[
        dict(rise_ps=[rising(t)[j] for t in first], width_ps=[widths(t)[j] for t in first])
        for j in range(len(words))])
    return dict(inputs=inputs, outputs=outputs, q=q, timing=timing, levels=stats, overlap=waves)
