"""Check pulse propagation, receiver inputs and stored results independently."""

from bisect import bisect_left, bisect_right
from collections import Counter
from hashlib import sha256
import re

from surfing.tile import run as tile
from surfing.tile.measure import (check_pair, check_q, expected, overlap, payload_sha256,
                                  span, transactions)
from surfing.tile.trace import read_raw, edges, events, widths


def reads(time, signals, q, samples, results, vdd):
    """Use both samples around each read. Treat weak or changing bits as unknown."""
    rows = []
    for stamp, want in zip(samples, results, strict=True):
        j = bisect_left(time, stamp)
        if not 0 < j < len(time):
            raise ValueError("missing read interval")
        got = unknown = 0
        for bit, node in enumerate(q):
            pair = signals[node][j-1:j+1]
            if min(pair) >= .9*vdd:
                got |= 1 << bit
            elif max(pair) > .1*vdd:
                unknown |= 1 << bit
        rows.append(dict(time_ps=stamp, expected=hex(want), high=hex(got),
                         unknown=hex(unknown), bad_bits=((got ^ want) | unknown).bit_count()))
    return rows


def issue(nodes, signals, traces, vdd):
    for pin in nodes:
        trace = traces[pin]
        if (signals[pin][0] > .1*vdd or signals[pin][-1] > .1*vdd or
                len(trace["rise_ps"]) != len(trace["fall_ps"])):
            return "incomplete"
        if min(trace["peak_v"], default=vdd) < .9*vdd or min(widths(trace), default=1) <= 0:
            return "runt"


def tx_holds(time, data, launch, bits, vdd):
    """The static input must hold throughout the high launch pulse."""
    openings, closings = launch["rise_ps"], launch["fall_ps"]
    for j, (a, b, bit) in enumerate(zip(openings, closings, bits, strict=True)):
        start = bisect_left(time, a)-1
        end = bisect_right(time, b)
        if start < 0 or end >= len(time):
            raise ValueError("incomplete launch window")
        active = data[start:end+1]
        if (bit and min(active) < .9*vdd) or (not bit and max(active) > .1*vdd):
            return j
    return None


def logic(pair, bits, traces, signals, time, vdd):
    bad = issue(pair, signals, traces, vdd)
    if bad:
        return bad
    pulses = events(pair, traces)
    if len(pulses) != len(bits):
        return "missing" if len(pulses) < len(bits) else "extra"
    if [value for _, _, value in pulses] != bits:
        return "wrong"
    try:
        check_pair(pair, pulses, signals, time, vdd)
    except ValueError:
        return "overlap"


def gate_inputs(gate):
    for index, source in enumerate(gate["args"]):
        prefix = f"pin_xg{gate['id']}_{'abc'[index]}"
        yield source, (prefix + "t", prefix + "f")


def launch_pins(d):
    """Each transmitter has one D and launch input, even with four rail pairs."""
    pairs = [(i, f"f{group[0]}", f"pin_xtx{bit}_d")
             for bit, group in enumerate(d["groups"]) for i in group]
    if sorted(p[0] for p in pairs) != d["graph"]["inputs"]:
        raise ValueError("incomplete transmitter mapping")
    if {p[1] for p in pairs} != set(d["pins"]["leaves"][0]):
        raise ValueError("missing transmitter launch pin")
    return pairs


def first_products(d, time, signals):
    """On the zero launch, find an AND with two good inputs and a weak result."""
    root = d["source"]["rise_ps"]
    end = root + d["source"]["period_ps"]
    if d["source"]["words"][0] != 0 or time[-1] < end:
        raise ValueError("need a full zero-launch period")
    start, stop = bisect_left(time, root), bisect_right(time, end)
    vdd = d["supply_v"]

    def pulse(name):
        volts = signals[name][start:stop]
        trace = edges(time[start:stop], volts, vdd/2)
        return dict(peak_v=round(max(volts), 5), rise_ps=trace["rise_ps"],
                    fall_ps=trace["fall_ps"])

    g = d["graph"]
    tx = {f"n{i}": pulse(f"n{i}") for i in g["inputs"]}
    and_level = min(n["level"] for n in g["nodes"] if n["op"] == "sand")
    products = [n for n in g["nodes"] if n["op"] == "sand" and n["level"] == and_level]
    weak = {}
    for n in products:
        i = n["id"]
        out = pulse(f"n{i}")
        if out["peak_v"] >= .9*vdd:
            continue
        a, b = (pulse(arg[1]) for _, arg in gate_inputs(n))
        overlap = None
        if all(len(t["rise_ps"]) == len(t["fall_ps"]) == 1 for t in (a, b)):
            overlap = round(min(a["fall_ps"][0], b["fall_ps"][0]) -
                            max(a["rise_ps"][0], b["rise_ps"][0]), 3)
        weak[f"n{i}"] = dict(overlap_ps=overlap, af=a, bf=b, fast=pulse(f"f{i}"),
                             output=out, other_peak_v=pulse(f"t{i}")["peak_v"])
    return dict(start_ps=root, end_ps=end, products=len(products), weak=weak,
                tx_pairs=len(tx), weak_tx={n: t for n, t in tx.items() if t["peak_v"] < .9*vdd})


def first_levels(d, time, signals):
    """Keep the lowest first-period data and assist peaks through the first ANDs."""
    start = d["source"]["rise_ps"]
    stop = start+d["source"]["period_ps"]
    begin, end = bisect_left(time, start), bisect_right(time, stop)
    nodes = d["graph"]["nodes"]
    depth = min(n["level"] for n in nodes if n["op"] == "sand")

    def weakest(pins):
        peak, pin = min((max(signals[n][begin:end]), n) for n in pins)
        trace = edges(time[begin:end], signals[pin][begin:end], .5*d["supply_v"])
        return dict(pin=pin, maximum_v=round(peak, 5), rise_ps=trace["rise_ps"],
                    fall_ps=trace["fall_ps"])

    result = []
    for level in range(depth+1):
        outputs = (d["graph"]["inputs"] if not level else
                   [n["id"] for n in nodes if n["level"] == level])
        result.append(dict(level=level, data=weakest(f"n{i}" for i in outputs),
                           assist=weakest(d["pins"]["leaves"][level])))
    return result


def read_fault(d, reads, time, signals, traces, want):
    """Inspect the first wrong stored bit within half a period of its final assist."""
    for launch, row in enumerate(reads):
        if not row["bad_bits"]:
            continue
        mismatch = (int(row["expected"], 16) ^ int(row["high"], 16)) | int(row["unknown"], 16)
        bit = (mismatch & -mismatch).bit_length()-1
        node = d["graph"]["outputs"][bit]
        fast = f"f{node}"
        result = dict(launch=launch, bit=bit, gate=node, status=row)
        if len(traces[fast]["rise_ps"]) != len(reads):
            return result
        center = traces[fast]["rise_ps"][launch]
        margin = d["source"]["period_ps"]/2
        a, b = bisect_left(time, center-margin), bisect_right(time, center+margin)
        gate = next(n for n in d["graph"]["nodes"] if n["id"] == node)
        pins = [pair[1-want[i][launch]] for i, pair in gate_inputs(gate)]
        pins.extend((fast, *tile.rail(node)))
        result["window_ps"] = [round(time[a], 3), round(time[b-1], 3)]
        result["pins"] = {
            pin: dict(maximum_v=round(max(signals[pin][a:b]), 5),
                      **edges(time[a:b], signals[pin][a:b], .5*d["supply_v"])) for pin in pins}
        return result


def audit(d, time, signals):
    vdd, src, pins = d["supply_v"], d["source"], d["pins"]
    g = d["graph"]
    words, period = src["words"], src["period_ps"]
    roots = [src["rise_ps"] + j*period for j in range(len(words))]
    traces = {pin: edges(time, volts, vdd/2) for pin, volts in signals.items()}
    if traces["clk"]["rise_ps"] != roots:
        raise ValueError("wrong launch times")
    truth = [expected(g, w) for w in words]
    results = [tile.graph.reference(d["name"], w) for w in words]
    want = list(map(list, zip(*truth, strict=True)))
    gates = {gate["id"]: gate for gate in g["nodes"]}
    extracted = not d["annotation"].get("ideal")
    errors = Counter()
    witnesses = {}
    levels = []
    data = {}

    def record(family, reason, pin, nodes, **details):
        errors[family + "_" + reason] += 1
        if family not in witnesses:
            witnesses[family] = dict(pin=pin, reason=reason, **details, edges={
                n: dict(**traces[n], maximum_v=round(max(signals[n]), 5)) for n in nodes})

    for level, leaves in enumerate(pins["leaves"]):
        stats = Counter()
        delays, fast_delays, phase = [], [], []
        for spine in pins["spines"]:
            tap = spine[level]
            error = issue([tap], signals, traces, vdd)
            if error or len(traces[tap]["rise_ps"]) != len(words):
                record("tap", error or "count", tap, [tap])
                stats["bad_taps"] += 1
        drivers = (launch_pins(d) if level == 0 else
                   [(int(leaf[1:]), leaf, None) for leaf in leaves])
        for i, leaf, port in drivers:
            fast = traces[leaf]["rise_ps"]
            if leaf == f"f{i}":
                bad_fast = issue([leaf], signals, traces, vdd)
                if bad_fast or len(fast) != len(words):
                    stats["bad_fast"] += 1
                    record("fast", bad_fast or "count", leaf, [leaf])
                else:
                    fast_delays.extend(t-r for t, r in zip(fast, roots))
                    if extracted and port:
                        miss = tx_holds(time, signals[port], traces[leaf], want[i], vdd)
                        if miss is not None:
                            record("tx", "hold", i, [port, leaf], launch=miss)
                            stats["bad_tx"] += 1
            pair = tile.rail(i)
            if extracted and i in gates:
                inputs = []
                for source, arg in gate_inputs(gates[i]):
                    inputs.extend(arg)
                    bad = logic(arg, want[source], traces, signals, time, vdd)
                    stats["sink_pairs"] += 1
                    if bad:
                        stats["bad_sinks"] += 1
                        record("sink", bad, arg[0], [*tile.rail(source), *arg],
                               expected=want[source])
            else:
                inputs = [port] if extracted and port else []
            bad = logic(pair, want[i], traces, signals, time, vdd)
            if bad:
                stats["bad_data"] += 1
                record("data", bad, i, [*inputs, leaf, *pair], expected=want[i])
            else:
                data[i] = events(pair, traces)
                rises = [p[0] for p in data[i]]
                delays.extend(t-r for t, r in zip(rises, roots))
                if len(fast) == len(words):
                    skew = [t-f for t, f in zip(rises, fast)]
                    phase.extend(skew)
                    if max(map(abs, skew)) > period/2:
                        stats["out_of_phase"] += 1
                        record("phase", "skew", i, [*inputs, leaf, *pair])
        levels.append(dict(level=level, pairs=len(drivers), fast_pins=len(leaves), **stats,
                           data_delay_ps=span(delays) if delays else None,
                           data_minus_fast_ps=span(phase) if phase else None,
                           fast_delay_ps=span(fast_delays) if fast_delays else None))

    rx = []
    for j, i in enumerate(g["outputs"]):
        pair = [f"pin_xrx{j}_{rail}" for rail in ("one", "zero")] if extracted else tile.rail(i)
        rx.append(pair)
        bad = logic(pair, want[i], traces, signals, time, vdd)
        if bad:
            record("receiver", bad, j, [*pair, pins["q"][j]])
    stamps = [t + 2*period for t in roots]
    q = reads(time, signals, pins["q"], stamps, results, vdd)
    try:
        windows = check_q(time, signals, traces, dict(pins, outputs=rx), results, stamps, vdd)
    except (IndexError, ValueError) as error:
        errors["q"] += 1
        witnesses["q"] = str(error)
        windows = None
    result = dict(verdict="fail" if errors else "pass", errors=errors, first=witnesses,
                  levels=levels, reads=q, q_windows=windows)
    if len(data) == len(g["inputs"])+len(g["nodes"]):
        inputs = transactions(g["inputs"], data, len(words))
        outputs = transactions(g["outputs"], data, len(words))
        result["overlap"] = overlap(g, inputs, outputs, data)
    if extracted and words[0] == 0:
        result["first_products"] = first_products(d, time, signals)
        result["first_levels"] = first_levels(d, time, signals)
    if extracted and any(row["bad_bits"] for row in q):
        result["read_fault"] = read_fault(d, q, time, signals, traces, want)
    return result


def measure(d, dest):
    if (dest / "run.sp").read_text() != d["deck"]:
        raise ValueError("deck differs from the requested configuration")
    path = dest / "trace.raw"
    time, signals = read_raw(path, d["source"]["stop_ps"])
    current = signals.pop("i(vdd)", None)
    result = audit(d, time, signals)
    if current is not None:
        result["vdd_energy_pj"] = round(-d["supply_v"]*sum(
            (b-a)*(i+j)/2 for a,b,i,j in zip(time, time[1:], current, current[1:])), 5)
    with path.open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))
    result.update(name=d["name"], corner=d["corner"], supply_v=d["supply_v"],
                  temperature_c=d["temperature_c"], step_ps=d["step_ps"], source=d["source"],
                  by_output=d["by_output"], spine_wn_um=d["wn"], annotation=d["annotation"],
                  ngspice=version[0].decode(), samples=len(time), samples_sha256=payload_sha256(path),
                  deck_sha256=sha256(d["deck"].encode()).hexdigest(), includes_sha256={
                      p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(dest.glob("*.spice"))})
    return result
