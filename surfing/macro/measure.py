"""Measure pulses at metal probes and at the far ends of extracted RC networks."""

from bisect import bisect_left, bisect_right
from hashlib import sha256

from surfing.arithmetic import add2
from surfing.tile.trace import edges


def limits(voltage, group):
    return [round(min(min(voltage[k]) for k in group), 5),
            round(max(max(voltage[k]) for k in group), 5)]


def overlap(trace, bank):
    """Half-supply overlap of all old result bits with the next bank of active rails."""
    old = [add2.events(trace, rails)[:-1] for rails in trace["pins"]["outputs"]]
    new = [add2.events(trace, add2.rails(k))[1:] for k in bank]
    return [round(min(b for _, b, _ in group) - max(a for a, _, _ in group), 3)
            for group in zip(*old, *new, strict=True)]


def leads(trace):
    """Signed time from the last new input rise to the first old output rise."""
    vectors = add2.vectors(trace)
    return [round(min(old["rise_ps"])-max(new["rise_ps"]), 4)
            for old, new in zip(vectors["outputs"][:-1], vectors["inputs"][1:], strict=True)]


def live_arithmetic(trace, stages):
    """Old arithmetic pulses high across the entire next TX rise span."""
    gates = {key: add2.events(trace, add2.rails(key))
             for row in stages for key, op, *_ in row if op != "sbuf"}
    active = []
    for i, launch in enumerate(add2.vectors(trace)["inputs"][1:]):
        low, high = min(launch["rise_ps"]), max(launch["rise_ps"])
        active.append([pin for events in gates.values() for a, b, pin in [events[i]]
                       if a < low and b > high])
    return active


def settled(trace, time, voltage, supply, period, words):
    """Intersect contiguous 90% Q intervals containing each two-period sample."""
    windows = []
    for i, expected in enumerate(words):
        root = 500+i*period
        for b, pin in enumerate(trace["pins"]["q"]):
            q = voltage[pin]
            def valid(v):
                return v >= .9*supply if expected & (1 << b) else v <= .1*supply
            a = z = bisect_left(time, root+2*period)
            if not valid(q[a]):
                raise ValueError(f"Bad stored result at bit {b}, launch {i}")
            while a and valid(q[a-1]):
                a -= 1
            while z+1 < len(time) and valid(q[z+1]):
                z += 1
            windows.append((time[a]-root, time[z]-root))
    return [round(max(a for a, _ in windows), 3), round(min(z for _, z in windows), 3)]


def loads(trace, time, voltage, monitor, supply):
    """Check that each receiving MOS gate sees the same pulse as the routed label."""
    pulses = {net for net in trace["edges"] if net.endswith(("t", "f"))}
    pulses.update(trace["pins"]["taps"])
    high, gaps, delays = [], [], []
    pins = 0
    for terminal, net in sorted(monitor["loads"].items()):
        if net not in pulses:
            continue
        pins += 1
        signal = voltage[terminal]
        crossings = edges(time, signal, .5*supply)
        ideal = trace["edges"][net]
        for edge in ("rise_ps", "fall_ps"):
            if len(crossings[edge]) != len(ideal[edge]):
                raise ValueError(f"{terminal} has different {edge} count from {net}")
        rises = crossings["rise_ps"]
        falls = crossings["fall_ps"]
        delays.extend(a-b for a, b in zip(rises, ideal["rise_ps"], strict=True))
        high.extend(crossings["peak_v"])
        gaps.extend([signal[0], signal[-1]])
        for a, b in zip(falls, rises[1:]):
            gaps.append(min(signal[bisect_left(time, a):bisect_left(time, b)]))
    return dict(pins=pins, pulses=len(delays), min_peak_v=min(high),
                max_low_v=round(max(gaps), 5),
                relative_rise_ps=[round(min(delays), 3), round(max(delays), 3)])


def launch_hold(trace, time, voltage, monitor, supply):
    """Check held data at every TX input during the high part of the launch pulse."""
    inputs = [(key, int(net[1])) for key, net in monitor["loads"].items()
              if net in ("d0", "d1", "d2", "d3")]
    strobes = [edges(time, voltage[key], supply/2)
               for key, net in monitor["loads"].items() if net == "f0"]
    if len(strobes) != 16 or len(inputs) != 16:
        raise ValueError("Incorrect TX gate coverage")
    period = trace["source"]["period_ps"]
    hold = []
    for i, word in enumerate(trace["source"]["words"]):
        start = min(s["rise_ps"][i] for s in strobes)
        end = max(s["fall_ps"][i] for s in strobes)
        left = bisect_right(time, start)-1
        right = bisect_left(time, end)+1
        for pin, bit in inputs:
            samples = voltage[pin][left:right]
            if (min(samples) if (word >> bit) & 1 else supply-max(samples)) < .9*supply:
                raise ValueError(f"Unstable TX input {pin} for launch {i}")
        if i+1 < len(trace["source"]["words"]):
            # The next data edge starts 15 ps before its half-supply crossing.
            hold.append(500+(i+.75)*period-15-end)
    return round(min(hold), 3)


def energy(time, current, supply, count):
    """Integrate energy drawn from the one VDD source, including startup and drain."""
    work = sum((time[i]-time[i-1])*(current[i]+current[i-1]) for i in range(1, len(time)))
    return round(-.5*work*supply/count, 6)


def evaluate(macro, args, net, time, voltage, validator=None):
    deck, _, monitor = net
    count = len(args["words"])
    supply = add2.PVT[args["corner"]][0]
    period = args["period"]
    trace = add2.trace(args, time, {key: voltage[key] for key in macro.terminals})
    trace["deck_sha256"] = sha256(deck.encode()).hexdigest()
    report = dict(name=args["name"], launches=count, period_ps=period, step_ps=args["step"],
                  corner=args["corner"], deck_sha256=trace["deck_sha256"],
                  supply_energy_pj_per_launch=energy(time, voltage["i(vdd)"], supply, count),
                  voltage_range_v={key: limits(voltage, monitor[key])
                                   for key in ("vdd", "vss", "dynamic")})
    try:
        if validator is None:
            report.update(add2.measure(trace, time, voltage))
            report["half_adder_overlap_ps"] = overlap(trace, ("lo", "cy"))
            report["old_arithmetic_high"] = live_arithmetic(trace, add2.stages(args["links"]))
        else:
            report.update(validator(trace, time, voltage))
        window = settled(trace, time, voltage, supply, period, report["output_words"])
        if window[0] > 2*period-20 or window[1] < 2*period+20:
            raise ValueError("Stored outputs outside the observation band")
        report.update(q_window_ps=window,
                      tx_overlap_ps=overlap(trace, add2.INPUTS),
                      before_first_old_output_ps=leads(trace),
                      receiving_gates=loads(trace, time, voltage, monitor, supply),
                      tx_hold_ps=launch_hold(trace, time, voltage, monitor, supply))
        data = report["receiving_gates"]
        if data["min_peak_v"] < .9*supply or data["max_low_v"] > .1*supply:
            raise ValueError("Incomplete pulse level or recovery at a receiving gate")
        if max(abs(d) for d in data["relative_rise_ps"]) > period/2:
            raise ValueError("A receiving gate crossed outside the expected wave")
        if args["links"] == 5 and not args["name"].endswith(("_early", "_late")):
            if min(report["before_first_old_output_ps"]) <= 0:
                raise ValueError("New launch did not precede the first old result")
            if min(report["half_adder_overlap_ps"]) <= 0:
                raise ValueError("Missing half-adder overlap")
        report["passed"] = True
    except ValueError as error:
        report.update(passed=False, reason=str(error))
    return report, trace
