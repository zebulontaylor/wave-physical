"""Find read phases for consecutive result weights, always grouping all four dots."""

from bisect import bisect_left, bisect_right
from math import ceil, floor

from surfing.tile.measure import graph
from surfing.tile.trace import edges, events


def windows(r, time):
    """Bound valid values by actual neighboring samples around each 10/90% crossing."""
    words = [graph.reference(r["name"], w) for w in r["source"]["words"]]
    if [out["word"] for out in r["outputs"]] != words:
        raise ValueError("Grouping requires all expected arithmetic pulses")
    roots = r["edges"]["clk"]["rise_ps"]
    result = []
    for bit, pin in enumerate(r["pins"]["q"]):
        pulses = events(r["pins"]["outputs"][bit], r["edges"])
        endpoints = r["q_thresholds"][pin]
        low, high = -roots[0], time[-1]-roots[-1]
        prev, counts = 0, dict(rise_ps=0, fall_ps=0)
        for j, (word, pulse, root) in enumerate(zip(words, pulses, roots, strict=True)):
            value = word >> bit & 1
            if value != pulse[2]:
                raise ValueError(f"Wrong result at bit {bit} launch {j}")
            if value == prev:
                continue
            prev = value
            key = "rise_ps" if value else "fall_ps"
            k = counts[key]
            start = endpoints["10" if value else "90"][key][k]
            end = endpoints["90" if value else "10"][key][k]
            mid = r["edges"][pin][key][k]
            if not pulse[0] < mid or not start < mid < end:
                raise ValueError(f"Unmatched receiver transition on {pin}")
            counts[key] += 1
            low = max(low, time[bisect_right(time,end)]-root)
            if j:
                high = min(high, time[bisect_left(time,start)-1]-roots[j-1])
        for mark in [r["edges"][pin], *endpoints.values()]:
            if any(len(mark[k]) != n for k,n in counts.items()):
                raise ValueError(f"Extra edge on {pin}")
        result.append([round(low,3), round(high,3)])
    return result


def groups(bounds, period, setup, hold):
    """Take the longest feasible prefix. Shortening one cannot ease a later group."""
    if len(bounds) != 40:
        raise ValueError("Need the four 10-bit results")
    common = [[max(a for a,_ in bounds[i::10]), min(b for _,b in bounds[i::10])]
              for i in range(10)]
    limits = [[ceil(a+setup),floor(b-hold)] for a,b in common]
    invalid = [i for i,(a,b) in enumerate(limits) if a>b]
    result = dict(setup_ps=setup, hold_ps=hold, weights_ps=limits, blocked_weights=invalid)
    if invalid:
        return result
    selected = []
    start = 0
    while start < len(limits):
        a,b = limits[start]
        end = start+1
        while end < len(limits):
            left,right = limits[end]
            if max(a,left) > min(b,right):
                break
            a,b = max(a,left), min(b,right)
            end += 1
        natural = [j*period/2 for j in range(1,2*b//period+1) if a <= j*period/2 <= b]
        selected.append(dict(weights=list(range(start,end)), admissible_ps=[a,b],
                             center_ps=(a+b)//2, root_edges_ps=natural))
        start = end
    return result | dict(groups=selected)


def analyze(r, time, signals):
    from surfing.readout.measure import budgets
    limits = windows(r, time)
    p = r["source"]["period_ps"]
    budget = budgets("one")
    data_slew = []
    for pin in r["pins"]["q"]:
        low,high = [edges(time,signals[pin],r["supply_v"]*f) for f in (.2,.8)]
        for side in ("rise_ps","fall_ps"):
            data_slew.extend(abs(x-y) for x,y in zip(low[side],high[side],strict=True))
    dff = groups(limits,p,budget["setup"],budget["hold"])
    dff.update(budget_ps=budget, max_q_20_80_ps=round(max(data_slew),3),
               min_period_ps=budget["high"]+budget["low"])
    return dict(bit_windows_ps=limits, symmetric=groups(limits,p,20,20), dff_screen=dff)
