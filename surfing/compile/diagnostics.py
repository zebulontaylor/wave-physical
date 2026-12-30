"""Locate the shortest sampled reset and the least assisted gate evaluations."""

from bisect import bisect_left, bisect_right


def minimum(group, key, ps, **witness):
    if key not in group or ps < group[key]["ps"]:
        group[key] = dict(ps=round(ps, 3), **witness)


def recovery(report, pair, pulses, time, volts, vdd):
    """Use only contiguous samples where both rails are low, ignoring interpolation."""
    one, zero = (volts[p] for p in pair)
    for k, ((rise, width, _), (nxt, _, _)) in enumerate(zip(pulses, pulses[1:])):
        start = None
        best = 0.
        count = 0
        for j in range(bisect_right(time, rise+width), bisect_left(time, nxt)):
            if max(one[j], zero[j]) >= .1*vdd:
                start = None
            else:
                if start is None:
                    start = j
                best, count = max((best, count), (time[j]-time[start], j-start+1))
        minimum(report, "joint_low", best, pair=list(pair), after_launch=k, samples=count)
        if not count:
            report.setdefault("missed", []).append(dict(pair=list(pair), after_launch=k,
                                                        fall_ps=round(rise+width, 3), next_ps=nxt))


def trigger(report, op, index, launch, args, out, fast):
    """Estimate the enabling branch from the actual input levels at half supply."""
    # Each false AND input has a path of its own in the Folded and Tight
    # cells. The first such input can fire the false rail independently.
    if op == "sand" and not out[2]:
        branch = [min(event for event in args if not event[2])]
    elif op == "smaj":
        branch = sorted(event for event in args if event[2] == out[2])[:2]
    else:
        branch = args
    enable = max(t for t, _, _ in branch)
    close = min(t+w for t, w, _ in branch)
    on, off = fast
    witness = dict(gate=index, launch=launch)
    stats = report.setdefault(op, {"events": 0})
    stats["events"] += 1
    minimum(stats, "delay", out[0]-enable, **witness)
    minimum(stats, "with_fast", min(off, close)-max(on, enable), **witness)
