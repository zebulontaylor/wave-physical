"""Check complete pulses, conductor endpoints and static TX hold on the cut."""

from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
import re

from surfing.extracted.check import gate_inputs, tx_holds
from surfing.extracted.cone import check_cone
from surfing.tile.measure import expected, payload_sha256
from surfing.tile.trace import edges, events, read_raw


def guards(time, volts, launch, bits, roots, period, vdd):
    """Use the actual D input ramps between adjacent 10% launch crossings."""
    low = edges(time, volts, .1*vdd)
    high = edges(time, volts, .9*vdd)
    pulse = edges(time, launch, .1*vdd)
    if any(len(pulse[key]) != len(bits) for key in ("rise_ps", "fall_ps")):
        return None
    margins = []
    for i in range(1, len(bits)):
        if bits[i] == bits[i-1]:
            continue
        name = "rise_ps" if bits[i] else "fall_ps"
        start, finish = (low, high) if bits[i] else (high, low)
        crossings = [[t for t in mark[name] if abs(t-roots[i]) < period/2]
                     for mark in (start, finish)]
        if any(len(c) != 1 for c in crossings):
            return None
        margins.append((round(crossings[0][0]-pulse["fall_ps"][i-1], 3),
                        round(pulse["rise_ps"][i]-crossings[1][0], 3)))
    return margins


def input_overlap(gate, truth, traces, ideal):
    """Measure common high time at half supply, independently of the result bit."""
    arrivals = []
    for source, pair in gate_inputs(gate):
        if ideal:
            pair = [f"t{source}", f"n{source}"]
        if any(len(traces[n]["rise_ps"]) != len(traces[n]["fall_ps"]) for n in pair):
            return None
        pulses = events(pair, traces)
        if [bit for _, _, bit in pulses] != [bits[source] for bits in truth]:
            return None
        arrivals.append(pulses)
    return [round(min(t+w for t, w, _ in inputs)-max(t for t, _, _ in inputs), 3)
            for inputs in zip(*arrivals, strict=True)]


def extrema(time, values, traces):
    """Measure completed peaks and common reset troughs. Missing edges are checked separately."""
    pairs = [(n, "n"+n[1:]) for n in traces if re.fullmatch(r"t\d+", n)]
    pairs += [(n, n[:-1]+"f") for n in traces if re.fullmatch(r"pin_xg\d+_[abc]t", n)]
    pairs += [(n, n[:-3]+"zero") for n in traces if re.fullmatch(r"pin_xrx\d+_one", n)]
    peaks, troughs = [], []
    for pair in pairs:
        if any(len(traces[n]["rise_ps"]) != len(traces[n]["fall_ps"]) for n in pair):
            continue
        pulses = events(pair, traces)
        peaks.extend((v, n, j) for n in pair for j, v in enumerate(traces[n]["peak_v"]))
        for j, (event, nxt) in enumerate(zip(pulses, pulses[1:])):
            begin = bisect_right(time, event[0]+event[1])
            end = bisect_left(time, nxt[0])
            if begin < end:
                trough = min(max(values[n][k] for n in pair) for k in range(begin, end))
                troughs.append((trough, pair, j))
    stats = {}
    if peaks:
        value, pin, index = min(peaks)
        stats["lowest_peak"] = dict(v=value, pin=pin, pulse_on_pin=index)
    if troughs:
        value, pair, index = max(troughs)
        stats["highest_trough"] = dict(v=round(value, 5), pair=pair, after_event=index)
    return stats


def report(d, dest):
    if (dest/"run.sp").read_text() != d["deck"]:
        raise ValueError("changed cone")
    for name, text in d["cell_files"].items():
        if text != (dest/name).read_text():
            raise ValueError(f"changed {name}")
    src = d["source"]
    time, values = read_raw(dest/"trace.raw", src["stop_ps"])
    vdd = d["supply_v"]
    truth = [expected(d["graph"], word) for word in src["words"]]
    traces = {name:edges(time, v, vdd/2) for name, v in values.items()}
    roots = [src["rise_ps"]+i*src["period_ps"] for i in range(len(truth))]
    if traces["clk"]["rise_ps"] != roots:
        raise ValueError("bad launch schedule")
    (dest/"edges.json").write_text(json.dumps(traces, indent=2)+"\n")
    ideal = d["mode"] == "ideal"
    checks = check_cone(d["graph"], truth, time, values, traces, vdd, ideal)
    for name, peaks in checks["timing"]["peak_v"].items():
        trace = traces[name]
        low = edges(time, values[name], .1*vdd)
        if name not in checks["timing"]["failures"] and any(
                len(low[key]) != len(truth) for key in ("rise_ps", "fall_ps")):
            checks["timing"]["failures"][name] = dict(reason="10% crossing count", peak_v=peaks)
        if name in checks["timing"]["failures"]:
            checks["timing"]["failures"][name].update(
                max_v=round(max(values[name]), 5), rise_ps=trace["rise_ps"], fall_ps=trace["fall_ps"])
    hold, tx, gaps = {}, [], []
    for j, group in enumerate(d["groups"]):
        fast = f"f{group[0]}"
        if fast not in traces:
            continue
        tx.append(j)
        launch = traces[fast]
        if len(launch["rise_ps"]) != len(truth) or len(launch["fall_ps"]) != len(truth):
            hold[fast] = "no complete launch"
            continue
        inp = f"d{j}" if ideal else f"pin_xtx{j}_d"
        expected_bits = [bits[group[0]] for bits in truth]
        miss = tx_holds(time, values[inp], launch, expected_bits, vdd)
        if miss is not None:
            hold[fast] = miss
        intervals = guards(time, values[inp], values[fast], expected_bits, roots, src["period_ps"], vdd)
        if intervals is None:
            hold[fast] = "ambiguous 10% launch or D crossing"
        else:
            gaps.extend(intervals)
            if any(min(t) < 0 for t in intervals):
                hold[fast] = "D changes inside 10% launch"
    checks["hold"] = dict(transmitters=tx, failures=hold, changes=len(gaps),
                          min_hold_ps=min((t[0] for t in gaps), default=None),
                          min_setup_ps=min((t[1] for t in gaps), default=None))
    outputs = {}
    for i in d["targets"]:
        pair = [f"n{i}", f"t{i}"]
        observed = sorted((t, bit) for bit, pin in enumerate(pair) for t in traces[pin]["rise_ps"])
        outputs[f"g{i}"] = dict(bits=[row[i] for row in truth],
                                observed_rises=[bit for _, bit in observed],
                                true=traces[pair[1]], false=traces[pair[0]])
    indices = sorted(int(k[1:]) for k in values if re.fullmatch(r"t\d+", k))
    expected_ids = {index for j in tx for index in d["groups"][j]}
    for gate in d["graph"]["nodes"]:
        if gate["id"] in d["targets"]:
            expected_ids.update([gate["id"], *gate["args"]])
    if set(indices) != expected_ids:
        raise ValueError("expected all TX outputs, partial products, carry and sum gates")
    overlap = {f"g{g['id']}":input_overlap(g, truth, traces, ideal)
               for g in d["graph"]["nodes"] if g["id"] in indices}
    peaks, lags, phase = {}, [], {}
    for i in indices:
        f = f"f{i-i%4}" if i < 256 else f"f{i}"
        if len(traces[f]["rise_ps"]) != len(truth):
            continue
        stamp = traces[f]["rise_ps"][0]
        start, stop = [bisect_left(time, stamp+t) for t in (-100, 380)]
        peaks[f"n{i}"] = round(max(values[f"n{i}"][start:stop]), 5)
        if f"t{i}" not in checks["drivers"]["failures"]:
            pulses = events((f"t{i}", f"n{i}"), traces)
            skew = [round(t-r, 3) for (t, _, _), r in zip(pulses, traces[f]["rise_ps"], strict=True)]
            lags.extend(skew)
            if max(map(abs, skew)) > src["period_ps"]/2:
                phase[f"g{i}"] = skew
    checks["phase"] = dict(failures=phase, events=len(lags),
                           range_ps=[min(lags), max(lags)] if lags else None)
    passed = not any(test["failures"] for test in checks.values())
    with (dest/"trace.raw").open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    return dict(verdict="pass" if passed else "fail", mode=d["mode"],
                selection=d["selection"], active_cells=d["active_cells"],
                load_cells=d["load_cells"], source=src, data_offset_ps=d["data_offset_ps"],
                step_ps=d["step_ps"], corner=d["corner"], temperature_c=d["temperature_c"],
                supply_v=vdd, samples=len(time), ngspice=version, checks=checks,
                input_overlap_ps=overlap, data_extrema=extrema(time, values, traces),
                outputs=outputs, first_window_peak_v=peaks,
                annotation=d["annotation"], samples_sha256=payload_sha256(dest/"trace.raw"),
                deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                includes_sha256={p.name:sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(dest.glob("*.spice"))})
