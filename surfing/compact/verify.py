"""Replay the compact tile's endpoint crossings, load counts and read windows."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact.run import CASES, DRIVE_PS, HERE, circuit, drive, ramp_guards, run, summary
from surfing.optimized.archive import demand
from surfing.tile.trace import events
from graph import reference


def arithmetic(graph):
    """Compare exact arithmetic and TX wiring after removing only identity relays."""
    ids = list(graph["inputs"])
    levels = [0]*len(ids)
    nodes = []
    loads = Counter(graph["outputs"])
    for n in graph["nodes"]:
        args = n["args"]
        demand(n["id"] == len(ids) and all(levels[x] == n["level"]-1 for x in args),
               "gate bypasses a data stage")
        loads.update(args)
        levels.append(n["level"])
        if n["op"] == "sbuf":
            pin, = args
            ids.append(ids[pin])
        else:
            ids.append(len(graph["inputs"])+len(nodes))
            nodes.append((n["op"], tuple(ids[x] for x in args)))
    demand(all(1 <= loads[i] <= 2 for i in range(len(ids))), "unused or overloaded gate")
    demand(all(loads[i] == 2 for i in graph["inputs"]), "wrong TX fanout")
    return graph["input_bits"], nodes, [ids[x] for x in graph["outputs"]]


def receivers(data, expected, roots):
    """Reconstruct the full 10/90% aperture from ordered threshold crossings."""
    edges, pins = data["edges"], data["pins"]
    period = data["source"]["period_ps"]
    delay = data["capture_cycles"]*period + data["capture_shift_ps"]
    for bit, pin in enumerate(pins["q"]):
        high = data["q_thresholds"][pin]["90"]
        low = data["q_thresholds"][pin]["10"]
        for key, value, first, last in (("rise_ps", 1, low, high), ("fall_ps", 0, high, low)):
            changes = [j for j, word in enumerate(expected)
                       if (word >> bit & 1) == value and
                       ((expected[j-1] if j else 0) >> bit & 1) != value]
            pulses = events(pins["outputs"][bit], edges)
            for j, begin, half, end in zip(changes, first[key], edges[pin][key],
                                           last[key], strict=True):
                demand(pulses[j][0] < half < roots[j]+delay and begin < half < end,
                       f"unmatched Q transition at {pin}")
        for word, q, root in zip(expected, data["q"], roots, strict=True):
            start, end = q["stable_ps"]
            demand(q["word"] == word and start < q["time_ps"] == root+delay < end,
                   f"invalid read window at {pin}")
            want = word >> bit & 1
            trace = high if want else low
            rises, falls = trace["rise_ps"], trace["fall_ps"]
            state = sum(t <= start for t in rises) - sum(t <= start for t in falls)
            demand(state == want and not any(start < t < end for t in rises+falls),
                   f"wrong 10/90% level at {pin}")


def endpoints(data, d):
    pins, edges = data["pins"], data["edges"]
    source = data["source"]
    words = source["words"]
    roots = [source["rise_ps"] + j*source["period_ps"] for j in range(len(words))]
    demand(edges["clk"]["rise_ps"] == roots, "wrong clock")
    expected = [reference(d["name"], word) for word in words]
    arrivals = {key: [[] for _ in words] for key in ("inputs", "outputs")}
    for key, indices, values in (("inputs", d["graph"]["input_bits"], words),
                                  ("outputs", range(40), expected)):
        for pair, bit in zip(pins[key], indices, strict=True):
            stream = events(pair, edges)
            for (at, width, actual), word, times in zip(stream, values, arrivals[key], strict=True):
                demand(width > 0 and actual == (word >> bit & 1), f"wrong rail at {pair}")
                times.append(at)
    low = .9*d["supply_v"]
    for pin, trace in edges.items():
        if pin not in pins["q"]:
            demand(all(p >= low for p in trace["peak_v"]), f"runt pulse at {pin}")
    for taps in pins["spines"]:
        for tap in taps:
            demand(len(edges[tap]["rise_ps"]) == len(edges[tap]["fall_ps"]) == len(words),
                   "incomplete spine")
    for group, record in zip(pins["leaves"], data["levels"], strict=True):
        demand(len(group) == record["count"] and record["min_low_gap_ps"] > 0 and
               min(record["min_data_peak_v"], record["min_fast_peak_v"]) >= low and
               record["max_inactive_v"] < d["supply_v"]/2, "invalid internal pulse summary")
    for record in data["limits"].values():
        demand(all(witness["ps"] > 0 for witness in record.values()),
               "missing coincidence or causality")
    for old, new, row in zip(arrivals["outputs"][:-1], arrivals["inputs"][1:],
                             data["overlap"], strict=True):
        demand(row["input_span_ps"] == [min(new), max(new)] and
               row["before_first_old_output_ps"] == round(min(old)-max(new), 3) > 0 and
               row["old_arithmetic_high"] > 0 and row["old_arithmetic_pending"] > 0,
               "missing concurrent words")
    receivers(data, expected, roots)


def verify(case):
    kind, period, reads = CASES[case]
    d = circuit(kind, period)
    if case in DRIVE_PS:
        d = drive(d, DRIVE_PS[case])
    path = HERE / "traces" / f"{case}.json"
    payload = path.read_bytes()
    data = json.loads(payload)
    info = json.loads((HERE / f"{case}.json").read_bytes())
    demand(info == summary(d, data) | dict(trace_sha256=sha256(payload).hexdigest()),
           "trace or summary changed")
    demand(data["deck_sha256"] == sha256(d["deck"].encode()).hexdigest() and
           data["graph_sha256"] == run.graph_hash(d["graph"]), "stale circuit")
    demand(data["design_kind"] == kind and data["keeper"] and data["taper"] and
           (data["capture_cycles"], data["capture_shift_ps"]) == reads[-1], "wrong configuration")
    for key in ("pins", "source", "name", "supply_v", "temperature_c", "step_ps", "assist"):
        demand(d[key] == data[key], f"unexpected {key}")
    for file in d["libs"]:
        path = HERE.parent / file
        demand(sha256(path.read_bytes()).hexdigest() == data["includes_sha256"][path.name],
               f"stale {file}")
    demand(arithmetic(d["graph"]) == arithmetic(run.build("tile", "fused")),
           "arithmetic differs from fused tile")
    demand(data["input_margins"] == ramp_guards(d, data["tx_low"], data["tx_timing"]),
           "different input margins")
    if "failure" not in data:
        trials = data["read_trials"]
        demand([(t["cycles"], t["shift_ps"]) for t in trials] == reads and trials[-1]["passed"],
               "wrong capture schedule")
        endpoints(data, d)
    return info


if __name__ == "__main__":
    for name in sys.argv[1:] or CASES:
        row = verify(name)
        print(name, "PASS" if row["passed"] else "recorded failure")
