"""Read stored words and trace incorrect pulses after a rejected measurement."""

from bisect import bisect_left
from collections import Counter

from surfing.tile.measure import expected
from surfing.tile.trace import edges, events, read_raw
from graph import reference


def diagnose(d, dest, *, cycles=2, shift=0):
    g, vdd, source = d["graph"], d["supply_v"], d["source"]
    time, signals = read_raw(dest / "trace.raw", source["stop_ps"])
    words = source["words"]
    period = source["period_ps"]
    truth = [expected(g, w) for w in words]

    # Preserve an indeterminate sample if either neighboring point is
    # outside the 10/90% limits or the two points disagree.
    samples = []
    for j, word in enumerate(words):
        stamp = source["rise_ps"] + (j+cycles)*period + shift
        k = bisect_left(time, stamp)
        value = 0
        for i, pin in enumerate(d["pins"]["q"]):
            pair = signals[pin][k-1:k+1]
            if min(pair) >= .9*vdd:
                value |= 1 << i
            elif max(pair) > .1*vdd:
                value = None
                break
        samples.append(dict(launch=j, time_ps=stamp, expected=reference(g["name"], word),
                            measured=value))
    result = dict(reads=samples)
    bad = next((s for s in samples if s["expected"] != s["measured"]), None)
    if bad is None or bad["measured"] is None:
        return result

    traces = {p: edges(time, v, vdd/2) for p, v in signals.items() if p != "i(vdd)"}
    nodes = {n["id"]: n for n in g["nodes"]}
    counts = Counter()
    rail_events = {}
    for i in range(len(g["inputs"]) + len(nodes)):
        seq = rail_events[i] = events((f"t{i}", f"n{i}"), traces)
        if i in nodes and [e[2] for e in seq] != [row[i] for row in truth]:
            counts[nodes[i]["op"]] += 1
    result["wrong_sequences"] = dict(counts)

    j = bad["launch"]
    error = bad["measured"] ^ bad["expected"]
    bit = (error & -error).bit_length() - 1
    result["bit"] = bit
    path = result["path"] = []

    def pulses(i):
        fast = traces[f"f{i}"]["rise_ps"][j]
        return [dict(bit=v, rise_ps=t, fall_ps=round(t+w, 3))
                for t, w, v in rail_events[i] if abs(t-fast) < period/2]

    # Follow one incorrect fanin back from the first wrong receiver.
    i = g["outputs"][bit]
    while i in nodes:
        args = nodes[i]["args"]
        path.append(dict(id=i, op=nodes[i]["op"], expected=truth[j][i], events=pulses(i),
                         args=args, operands=[truth[j][a] for a in args],
                         previous=[truth[j-1][a] for a in args] if j else None))
        i = next((a for a in args if a in nodes and
                  [e["bit"] for e in pulses(a)] != [truth[j][a]]), None)
    return result
