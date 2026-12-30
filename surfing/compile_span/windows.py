"""Intersect measured gate input, assist and spacer intervals across words."""

from bisect import bisect_left, bisect_right
from statistics import median

from surfing.extracted.check import gate_inputs
from surfing.tile.trace import edges, events, read_raw


def low_span(time, signals, limit, start, end):
    """Longest consecutive run of samples with every incoming rail below limit."""
    first = None
    best = start, start
    for j in range(bisect_right(time, start), bisect_left(time, end)):
        if any(v[j] >= limit for v in signals):
            first = None
        else:
            if first is None:
                first = time[j]
            if time[j] - first > best[1] - best[0]:
                best = first, time[j]
    return best


def intersect(windows, key, start, end, root):
    left, right = windows.get(key, (-float("inf"), float("inf")))
    windows[key] = max(left, start-root), min(right, end-root)


def observe(d, path, windows):
    """Call only after the full electrical audit passes, including all sink pins."""
    src = d["source"]
    time, volts = read_raw(path, src["stop_ps"])
    vdd = d["supply_v"]
    traces = {p: edges(time, v, vdd/2) for p, v in volts.items() if p != "i(vdd)"}
    roots = traces["clk"]["rise_ps"]
    shift = d["annotation"]["odd_launch_shift_ps"]
    if shift:
        want = [t + (shift if k % 2 else 0) for k, t in enumerate(roots)]
        if (traces["inject"]["rise_ps"] != want or
                traces["inject"]["fall_ps"] != traces["clk"]["fall_ps"]):
            raise ValueError("launch perturbation differs from requested schedule")
    for node in d["graph"]["nodes"]:
        i = node["id"]
        fast = traces[f"f{i}"]
        pairs = [pair for _, pair in gate_inputs(node)]
        signals = [volts[pin] for pair in pairs for pin in pair]
        inputs = [events(pair, traces) for pair in pairs]
        previous = None
        for k, (root, *pulses) in enumerate(zip(roots, *inputs, strict=True)):
            rises = [t for t, _, _ in pulses]
            falls = [t+w for t, w, _ in pulses]
            start = max(max(rises), fast["rise_ps"][k])
            end = min(min(falls), fast["fall_ps"][k])
            intersect(windows, ("active", i), start, end, root)
            if previous is not None:
                a, b = low_span(time, signals, .1*vdd, previous, min(rises))
                intersect(windows, ("spacer", i), a, b, roots[k-1])
            previous = max(falls)

    def moved(pairs):
        return [t for pair in pairs for t, _, _ in events(pair, traces)[1::2]]

    receivers = [(f"pin_xrx{i}_one", f"pin_xrx{i}_zero") for i in range(len(d["pins"]["q"]))]
    return dict(tx=moved(d["pins"]["inputs"]), rx=moved(receivers))


def limits(windows):
    result = {}
    for kind in ("active", "spacer"):
        width, i, a, b = min((b-a, i, a, b) for (k, i), (a, b) in windows.items() if k == kind)
        result[kind] = dict(gate=i, width_ps=round(width, 3), interval_ps=[round(a, 3), round(b, 3)])
    return result


def retention(base, sparse, removed, required):
    """Compare the common spacer to the same surviving gate in the source graph."""
    def widths(data):
        return {i: round(b-a, 3) for (kind, i), (a, b) in data.items() if kind == "spacer"}

    before, after = widths(base), widths(sparse)
    old = sorted(before.keys() - set(removed))
    fractions = []
    for i, j in zip(old, sorted(after), strict=True):
        if before[i] <= 0 or after[j] <= 0:
            raise ValueError("retention requires passing intervals")
        fractions.append((100*after[j]/before[i], i, j))
    percent, source, target = min(fractions)
    return dict(required_percent=required, min_percent=round(percent, 3),
                checked=len(fractions), below_required=sum(p < required for p, _, _ in fractions),
                source_gate=source, sparse_gate=target,
                before_ps=before[source], after_ps=after[target])


def motion(early, late):
    """Compare the same TX and receiver pin on each shifted odd launch."""
    result = {}
    for key in ("tx", "rx"):
        changes = [abs(b-a) for a, b in zip(early[key], late[key], strict=True)]
        result[key] = dict(events=len(changes), median_ps=round(median(changes), 3),
                           max_ps=round(max(changes), 3))
    return result
