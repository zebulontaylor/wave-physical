"""Check active-high latch banks against the settled bits for each launch."""

from bisect import bisect_left, bisect_right
from collections import Counter
from math import ceil, isfinite

from surfing.reference.measure import energy
from surfing.tile.trace import edges, payload_sha256, read_raw


READ_GUARD_PS = 20
DOT_OUTPUTS = tuple(f"sum{i}" for i in range(10))


def windows(time, voltage, supply, nominal, period, min_width=None):
    """Pair each complete pulse with its intended slot, including the low gaps."""
    low, mid, high = [edges(time, voltage, f * supply) for f in (.1, .5, .9)]
    if (voltage[0] > .1 * supply or voltage[-1] > .1 * supply or
            any(len(times) != len(nominal) for trace in (low, mid, high)
                for times in (trace["rise_ps"], trace["fall_ps"]))):
        raise ValueError("missing or extra gate crossings")
    result = []
    for i, (start, end) in enumerate(nominal):
        first, rise, top = [trace["rise_ps"][i] for trace in (low, mid, high)]
        drop, fall, last = [trace["fall_ps"][i] for trace in (high, mid, low)]
        if not (first <= rise <= top < drop <= fall <= last and
                start - .001 <= rise < start + period and
                (not result or result[-1][2] < first)):
            raise ValueError(f"invalid gate pulse at launch {i}")
        if min_width is None:
            if abs(rise - start) > .001 or abs(fall - end) > .001:
                raise ValueError(f"root edge off schedule at launch {i}")
        elif fall - rise < min_width:
            raise ValueError(f"gate high for {fall - rise:.3f} ps at launch {i}, need {min_width} ps")
        result.append((first, rise, fall, last))
    return result


def settled(time, voltage, bit, start, end, supply):
    """Return a conservative sampled rail interval enclosing [start, end]."""
    left = bisect_right(time, start) - 1
    right = bisect_left(time, end)
    if left < 0 or right >= len(time) or left > right:
        return None

    def valid(index):
        return voltage[index] >= .9 * supply if bit else voltage[index] <= .1 * supply

    if not all(valid(i) for i in range(left, right + 1)):
        return None
    while left and valid(left - 1):
        left -= 1
    while right + 1 < len(time) and valid(right + 1):
        right += 1
    return time[left], time[right]


def dot4(word):
    """Multiply four unsigned nibbles from each half of the packed operand."""
    return sum(((word >> i) & 15) * ((word >> (i + 16)) & 15) for i in range(0, 16, 4))


def output_word(time, volts, stamp, supply, ports=DOT_OUTPUTS):
    """Read physical output ports in increasing bit order, rejecting indeterminate bits."""
    sample = bisect_left(time, stamp)
    if not 0 < sample < len(time):
        return None
    result = 0
    for i, port in enumerate(ports):
        voltage = volts[port]
        before, after = voltage[sample-1], voltage[sample]
        if min(before, after) >= .9 * supply:
            result |= 1 << i
        elif max(before, after) > .1 * supply:
            return None
    return result


def validate(meta, time, read_ps, bank):
    """Require complete launch periods and bound the gap between samples."""
    supply = meta["supply_v"]
    launches, period = meta["launches_ps"], meta["period_ps"]
    stages, guard = meta["stages"], meta.get("guard_ps", 20)
    count = len(launches)
    if (not count or not stages or not all(stage[bank] for stage in stages)
            or min(supply, period, guard, launches[0]) <= 0
            or any(abs(b - a - period) > .001 for a, b in zip(launches, launches[1:]))
            or launches[-1] + period >= time[-1]):
        raise ValueError("invalid launch schedule or incomplete transient")
    if "step_ps" in meta and any(b - a > meta["step_ps"] + .001 for a, b in zip(time, time[1:])):
        raise ValueError("transient exceeds the maximum sample spacing")
    if read_ps is not None and not isfinite(read_ps):
        raise ValueError("invalid read delay")


def audit(meta, time, volts, read_ps=None):
    """Train a common read delay or check a fixed delay in ps from each launch."""
    validate(meta, time, read_ps, "latches")
    supply, guard = meta["supply_v"], meta.get("guard_ps", 20)
    launches, period = meta["launches_ps"], meta["period_ps"]
    stages, count = meta["stages"], len(launches)
    # ngspice writes node names in lowercase, including mixed-case pin names.
    volts = {name.lower(): values for name, values in volts.items()}
    errors, diagnostics = Counter(), []

    def fail(kind, pin, word, reason):
        errors[kind] += 1
        if errors[kind] <= 4:
            diagnostics.append(dict(kind=kind, pin=pin, word=word, reason=reason))

    read_bands = []
    summaries = []
    seen = set()
    for index, stage in enumerate(stages):
        start, end = stage["open_ps"], stage["close_ps"]
        if not 0 <= start < end < start + period:
            raise ValueError("invalid transparency interval")
        nominal = [(t + start, t + end) for t in launches]
        root = stage["root"].lower()
        gates = {}
        pins = {latch["gate"].lower() for latch in stage["latches"]}
        for pin in sorted(pins | {root}):
            try:
                width = None if pin == root else stage["min_leaf_ps"]
                gates[pin] = windows(time, volts[pin], supply, nominal, period, width)
            except ValueError as err:
                fail("gate", pin, None, str(err))
        if not pins.issubset(gates):
            continue
        common = [(min(p[0] for p in pulses), max(p[3] for p in pulses))
                  for pulses in zip(*(gates[pin] for pin in sorted(pins)), strict=True)]
        margins = []
        q_delays = []
        for latch in stage["latches"]:
            d, gate, q = (latch[k].lower() for k in ("d", "gate", "q"))
            bits = latch["values"]
            if q in seen or len(bits) != count or any(bit not in (0, 1) for bit in bits):
                raise ValueError(f"invalid expected bits for {q}")
            seen.add(q)
            pulses = gates[gate]
            for i, bit in enumerate(bits):
                first, last = common[i]
                band = settled(time, volts[d], bit, first - guard, last + guard, supply)
                if band is None:
                    fail("d", d, i, f"expected {bit} throughout {first - guard:.3f}–{last + guard:.3f} ps")
                else:
                    margins.append(min(first - band[0], band[1] - last))

            final = index == len(stages) - 1
            output = latch.get("output", q).lower()
            for pin in dict.fromkeys((q, output)):
                q_edges = edges(time, volts[pin], .5 * supply)
                crossings = sorted(q_edges["rise_ps"] + q_edges["fall_ps"])
                departures = [edges(time, volts[pin], .1 * supply)["rise_ps"],
                              edges(time, volts[pin], .9 * supply)["fall_ps"]]
                for i, bit in enumerate(bits):
                    opening = pulses[i][0]
                    # A repeated bit must stay at its rail even while the latch opens.
                    deadline = nominal[i][0] + stage["q_late_ps"] + guard
                    hold = opening if i and bits[i-1] == bit else deadline
                    next_open = pulses[i+1][0] if i+1 < count else time[-1]
                    band = settled(time, volts[pin], bit, hold, next_open, supply)
                    if band is None or deadline < opening or deadline >= next_open:
                        fail("q", pin, i, f"expected {bit} from {hold:.3f} to {next_open:.3f} ps")
                    else:
                        stable = max(opening, band[0])
                        q_delays.append(stable - nominal[i][0])
                        if final and pin == output:
                            read_bands.append((stable - launches[i], next_open - launches[i]))
                    # Ignore prefill state, but catch extra transitions within a window.
                    changes = bisect_right(crossings, deadline) - bisect_left(crossings, opening)
                    if changes > 1 or (i and changes != int(bits[i-1] != bit)):
                        fail("capture", pin, i, f"{changes} half-supply crossings during capture")
                    # A newly attained rail must survive the rest of the capture.
                    if any(opening <= t <= deadline for t in departures[bit]):
                        fail("capture", pin, i, "left the expected rail during capture")
        summaries.append(dict(stage=index, latches=len(stage["latches"]), gates=len(pins),
                              min_gate_high_ps=round(min(p[2] - p[1] for pin in pins
                                                         for p in gates[pin]), 3),
                              min_d_margin_ps=round(min(margins), 3) if margins else None,
                              max_q_delay_ps=round(max(q_delays), 3) if q_delays else None))

    return report(meta, time, volts, read_ps, read_bands, summaries, errors, diagnostics, fail)


def report(meta, time, volts, read_ps, read_bands, summaries, errors, diagnostics, fail,
           *, ports=None, expected_words=None, include_intervals=False):
    """Check the common output read and integrate supply energy for either circuit."""
    supply, guard = meta["supply_v"], meta.get("guard_ps", 20)
    launches, period = meta["launches_ps"], meta["period_ps"]
    count = len(launches)
    last = meta["stages"][-1]
    receivers = last["pulses"] if "pulses" in last else last["latches"]
    fixed = read_ps is not None
    margin = None
    if len(read_bands) == count * len(receivers):
        left = max(b[0] for b in read_bands)
        right = min(b[1] for b in read_bands)
        if not fixed and left < right:
            read_ps = round((left + right) / 2, 3)
        if read_ps is not None:
            margin = [round(read_ps - left, 3), round(right - read_ps, 3)]
    if margin is None or min(read_ps - left, right - read_ps) < READ_GUARD_PS:
        fail("read", None, None, "no common output read with 20 ps on both sides")

    expected, observed = [], []
    if "words" in meta:
        outputs = {latch["output"] for latch in receivers}
        if ports is None:
            ports = DOT_OUTPUTS
            expected = [dot4(word) for word in meta["words"]]
        else:
            expected = expected_words
        if (expected is None or outputs != set(ports) or len(ports) != len(receivers)
                or len(meta["words"]) != count or len(expected) != count):
            raise ValueError("incomplete physical output or operand list")
        if read_ps is not None:
            for i, launch in enumerate(launches):
                value = output_word(time, volts, launch + read_ps, supply, ports)
                observed.append(value)
                if value != expected[i]:
                    fail("output", None, i, f"expected {expected[i]}, read {value}")

    draw = energy(time, volts["i(vdd)"], supply, launches + [launches[-1] + period])
    occupied_start = ceil(read_ps / period) if read_ps is not None else None
    occupied = None
    if occupied_start is not None and 0 <= occupied_start < count:
        occupied = sum(draw["root_intervals_pj"][occupied_start:count]) / (count - occupied_start)
    total = draw["supply_energy_pj"]
    result = dict(verdict="fail" if errors else "pass", errors=dict(errors), diagnostics=diagnostics,
                  stages=summaries, launches=count, samples=len(time), area_um2=meta["area_um2"],
                  period_ps=period, guard_ps=guard, read_guard_ps=READ_GUARD_PS,
                  fixed_read=fixed, read_ps=read_ps, margin_ps=margin,
                  min_margin_ps=min(margin) if margin else None,
                  energy_pj=total, energy_fj_per_word=round(1000 * total / count, 6),
                  expected_words=expected, observed_words=observed, words_in_flight=occupied_start,
                  occupied_start=occupied_start, occupied_pj=round(occupied, 6) if occupied is not None else None,
                  occupied_mw=round(1000 * occupied / period, 6) if occupied is not None else None)
    if include_intervals:
        result["before_first_edge_pj"] = draw["before_first_edge_pj"]
        result["intervals_pj"] = draw["root_intervals_pj"][:count]
        result["drain_pj"] = draw["root_intervals_pj"][count]
    return result


def measure(meta, raw_path, read_ps=None):
    """Read the complete ngspice transient and bind the report to its samples."""
    time, volts = read_raw(raw_path, meta["stop_ps"])
    result = audit(meta, time, volts, read_ps)
    result["samples_sha256"] = payload_sha256(raw_path)
    return result
