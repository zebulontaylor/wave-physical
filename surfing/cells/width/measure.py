"""Check all active rails, reset nodes and stored bits in the tile slice."""

from bisect import bisect_left
from collections import defaultdict

from run import BUILD, CORNERS, OUTPUTS, SKEW_PS, internal, netlist, pins
from tile.trace import edges, events, read_raw


def enabling(inputs, op, bit):
    """Identify the last necessary edge, even when a third majority input fails."""
    if op == "smaj":
        inputs = sorted(x for x in inputs if x and x[2] == bit)[:2]
        if len(inputs) < 2:
            return None, None
    elif None in inputs:
        return None, None
    trigger = max(x[0] for x in inputs)
    overlap = min(x[0]+x[1] for x in inputs)-trigger
    return trigger, round(overlap, 3)


def group(observed, cuts):
    """Group by gate timing edge so a missed pulse doesn't shift later launches."""
    groups = [[] for _ in cuts[:-1]]
    for event in observed:
        j = bisect_left(cuts, event[0])-1
        if j < 0 or j >= len(groups):
            raise ValueError(f"edge outside the launch train {event}")
        groups[j].append(event)
    return groups


def valid_offsets(t, q, bit, supply, stamp, period):
    """Return intervals bracketed by valid samples within ±T/2 of the read."""
    half = period/2
    start = max(0, bisect_left(t, stamp-half)-1)
    end = min(len(t), bisect_left(t, stamp+half)+1)
    windows = []
    left = None
    for j in range(start, end):
        valid = q[j] >= .9*supply if bit else q[j] <= .1*supply
        if valid and left is None:
            left = j
        if left is not None and (not valid or j == end-1):
            right = j if valid else j-1
            lo = max(-half, t[left]-stamp)
            hi = min(half, t[right]-stamp)
            if lo < hi:
                windows.append((lo, hi))
            left = None
    return windows


def intersect(a, b):
    return [(max(x, u), min(y, v)) for x, y in a for u, v in b if max(x, u) < min(y, v)]


def rounded(offsets):
    return [[round(x, 3), round(y, 3)] for x, y in offsets]


def reset_time(t, high, low, corner, start, end, slot_start, next_timing_edge):
    """Include one full timestep after the last excursion from the reset bands."""
    def unsettled(k):
        return (any(z[k] > .1*corner.volts for z in low)
                or any(z[k] < .9*corner.volts for z in high))

    last = next((k for k in range(end-1, start-1, -1) if unsettled(k)), None)
    if last is None:
        return slot_start, True
    if last == end-1:
        # A missed guard needs the rest of the tail to quantify the overrun.
        limit = bisect_left(t, next_timing_edge)
        while last+1 < limit and unsettled(last+1):
            last += 1
        if last+1 >= limit:
            return t[last]+corner.step, False
    return t[last]+corner.step, True


def supply_metrics(t, amps, period, supply):
    if amps is None:
        return None
    tail = bisect_left(t, t[-1]-period/20)
    # ngspice counts current into the supply. Integrate signed charge to
    # average adjacent samples of the trapezoidal integrator.
    charge = [-(amps[k]+amps[k-1])*(t[k]-t[k-1])/2 for k in range(1, len(t))]
    return dict(initial_clear_na=round(-1e9*amps[0], 3),
                tail_mean_na=round(1e9*sum(charge[tail:])/(t[-1]-t[tail]), 3),
                total_pj=round(supply*sum(charge), 6))


def measure(case, mode, data):
    corner = data["corner"]
    dest = BUILD / case / mode
    deck, stop = netlist(case, mode, data)
    if (dest / "run.sp").read_text() != deck:
        raise ValueError(f"changed simulation input at {dest}")
    t, v = read_raw(dest / "trace.raw", stop)
    supply = CORNERS[corner].volts
    period = data["period_ps"]
    frames = data["records"]
    roots = [300+j*period for j in range(len(frames))]
    traces = {pin: edges(t, wave, supply/2) for pin, wave in v.items()
              if "." not in pin and pin != "i(vdd)"}
    pulses = defaultdict(list)
    for i in data["pins"]+[n["id"] for n in data["cells"]]:
        for pin in pins(i):
            if max(v[pin][0], v[pin][-1]) > .1*supply:
                raise ValueError(f"incomplete pulse on {pin}")
    for i in data["pins"]:
        pulses[i] = events(pins(i), traces)
        for j, (rise, width, bit) in enumerate(pulses[i]):
            value, at, span = frames[j]["events"][str(i)]
            if mode.startswith("skew_") and i in (1550, 1552):
                at += SKEW_PS[corner].get(j, 0)
            if value != bit or abs(rise-roots[j]-at) > .005 or abs(span-width) > .005:
                raise ValueError(f"cut input changed at {i}, launch {j}")
        if len(pulses[i]) != len(frames):
            raise ValueError(f"incomplete stream at {i}")

    for level in range(10, 15):
        name = f"f{level}"
        for root, frame, rise, fall in zip(roots, frames, traces[name]["rise_ps"],
                                           traces[name]["fall_ps"], strict=True):
            delay, width, _ = frame["taps"][str(level)]
            if abs(rise-root-delay) > .005 or abs(fall-rise-width) > .005:
                raise ValueError(f"timing pulse moved on {name}")
    rows = []
    offsets = [(-period/2, period/2)]
    missed = []
    overruns = []
    for n in data["cells"]:
        i = n["id"]
        fast = traces[f"f{n['level']}"]["rise_ps"]
        # Allocate a quarter period before each timing edge for early data.
        cut = [x-period/4 for x in fast] + [fast[-1]+3*period/4]
        gt, gf, t2, t3, tp, f2, f3, fp = internal(i, mode)
        high = [v[p] for p in (gt, gf, t2, f2, tp, fp)]
        low = [v[p] for p in (*pins(i), t3, f3)]

        for j, observed in enumerate(group(events(pins(i), traces), cut)):
            bit = frames[j]["events"][str(i)][0]
            inputs = [pulses[k][j] for k in n["args"]]
            trigger, overlap = enabling(inputs, n["op"], bit)
            start, end = [bisect_left(t, x) for x in cut[j:j+2]]
            if end > len(t)-1:
                raise ValueError("insufficient drain")
            errors = []
            on, off = pins(i)[::1 if bit else -1]
            peak = max(v[on][start:end])/supply
            quiet = max(v[off][start:end])/supply
            if peak < .9:
                errors.append("low_peak")
            if quiet >= .5:
                errors.append("false_rail")
            if len(observed) == 1 and observed[0][2] == bit:
                rise, width, _ = observed[0]
                pulses[i].append(observed[0])
                if trigger is None or not cut[j] < trigger < rise < rise+width < cut[j+1]:
                    errors.append("alignment")
            else:
                rise = width = None
                errors.append("wrong_pulses")
                pulses[i].append(None)

            ready, settled = reset_time(t, high, low, CORNERS[corner], start, end,
                                          cut[j], cut[j+1]+period/4)
            if not settled:
                errors.append("unsettled")
            if ready >= cut[j+1]:
                errors.append("reset")
                next_margin = None
                if j+1 < len(frames):
                    incoming = [pulses[k][j+1] for k in n["args"]]
                    value = frames[j+1]["events"][str(i)][0]
                    next_trigger, _ = enabling(incoming, n["op"], value)
                    if next_trigger is not None:
                        next_margin = round(next_trigger-ready, 3)
                overruns.append(dict(gate=i, launch=j, overrun_ps=round(ready-cut[j+1], 3),
                                     before_next_trigger_ps=next_margin))
            stored = None
            if i in OUTPUTS:
                stamp = roots[j]+2*period
                q = v[f"q{i}"]
                windows = valid_offsets(t, q, bit, supply, stamp, period)
                offsets = intersect(offsets, windows)
                right = bisect_left(t, stamp)
                pair = q[right-1:right+1]
                stored = 1 if min(pair) >= .9*supply else 0 if max(pair) <= .1*supply else None
                if stored != bit:
                    errors.append("storage")
                    before, after = t[right-1:right+1]
                    fraction = (stamp-before)/(after-before)
                    estimate = pair[0]+fraction*(pair[1]-pair[0])
                    missed.append(dict(gate=i, launch=j, bit=bit, windows_ps=rounded(windows),
                                       sample_offsets_ps=[round(x-stamp, 3) for x in (before, after)],
                                       samples=[round(x/supply, 5) for x in pair],
                                       interpolated=round(estimate/supply, 5)))
            rows.append(dict(gate=i, launch=j, bit=bit,
                             rise_ps=round(rise-roots[j], 3) if rise is not None else None,
                             width_ps=width, overlap_ps=overlap,
                             peak=round(peak, 5), quiet=round(quiet, 5),
                             recovery_ps=round(ready-trigger, 3) if trigger is not None else None,
                             ready_ps=round(cut[j+1]-ready, 3), stored=stored, errors=errors))
    current = supply_metrics(t, v.get("i(vdd)"), period, supply)
    return rows, current, dict(common_ps=rounded(offsets), misses=missed), overruns
