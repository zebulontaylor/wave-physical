"""Audit single-rail evaluate pulses, their FAST reset and the physical dot4 outputs."""

from collections import Counter

from surfing.tile.trace import edges, payload_sha256, read_raw

from .check import report, settled, validate, windows


def clocks(stage, launches, period, time, volts, supply, fail):
    """Check each root and leaf independently, including pulses on repeated data."""
    clocks = {}
    for pin_key, root_key, start_key, end_key, width_key in (
            ("fast", "root", "open_ps", "close_ps", "min_leaf_ps"),
            ("e", "eval_root", "eval_open_ps", "eval_close_ps", "min_eval_ps")):
        start, end = stage[start_key], stage[end_key]
        if not 0 <= start < end < start + period:
            raise ValueError("invalid pulse schedule")
        nominal = [(t + start, t + end) for t in launches]
        root = stage[root_key]
        pins = {pulse[pin_key] for pulse in stage["pulses"]}
        for pin in sorted(pins | {root}):
            width = None if pin == root else stage[width_key]
            try:
                clocks[pin] = windows(time, volts[pin], supply, nominal, period, width)
            except ValueError as err:
                fail(pin_key, pin, None, str(err))
    return clocks


def pulse_edges(time, voltage, supply, slots, bits, pin, fail):
    """Count transitions at all three thresholds and associate them with a launch."""
    highs = [i for i, bit in enumerate(bits) if bit]
    if voltage[0] > .1 * supply or voltage[-1] > .1 * supply:
        fail("reset", pin, None, "output is high at a trace boundary")
    for fraction in (.1, .5, .9):
        trace = edges(time, voltage, fraction * supply)
        rise, fall = trace["rise_ps"], trace["fall_ps"]
        if len(rise) != len(highs) or len(fall) != len(highs):
            fail("pulse", pin, None, f"{fraction:.0%} crossings {len(rise)}/{len(fall)}, expected {len(highs)}")
            continue
        for i, up, down in zip(highs, rise, fall, strict=True):
            opening, valid, closing, reset = slots[i]
            if not opening <= up <= valid <= closing <= down <= reset:
                fail("pulse", pin, i, f"{fraction:.0%} crossings at {up:.3f} and {down:.3f} ps")


def audit(meta, time, volts, read_ps=None, *, report_fn=report):
    """Train a guarded output read or check the same delay on fresh operands."""
    validate(meta, time, read_ps, "pulses")
    supply, guard = meta["supply_v"], meta["guard_ps"]
    launches, period = meta["launches_ps"], meta["period_ps"]
    stages = meta["stages"]
    errors, diagnostics = Counter(), []

    def fail(kind, pin, word, reason):
        errors[kind] += 1
        if errors[kind] <= 4:
            diagnostics.append(dict(kind=kind, pin=pin, word=word, reason=reason))

    seen, summaries, read_bands = set(), [], []
    for index, stage in enumerate(stages):
        gates = clocks(stage, launches, period, time, volts, supply, fail)
        margins, valid_delays, reset_delays, high_widths = [], [], [], []
        for pulse in stage["pulses"]:
            d, fast, e, x = (pulse[name] for name in ("d", "fast", "e", "x"))
            bits = pulse["values"]
            if x in seen or len(bits) != len(launches) or any(bit not in (0, 1) for bit in bits):
                raise ValueError(f"invalid expected bits for {x}")
            seen.add(x)
            if fast not in gates or e not in gates:
                continue
            slots = []
            for i, (launch, bit) in enumerate(zip(launches, bits, strict=True)):
                fast_open, fast_rise, fast_fall, _ = gates[fast][i]
                opening, eval_rise, eval_fall, closing = gates[e][i]
                next_fast = gates[fast][i+1][0] if i+1 < len(launches) else time[-1]
                if eval_rise - fast_rise < 20 or fast_fall - eval_fall < 20:
                    fail("aperture", e, i, "FAST must lead and trail E by 20 ps at half supply")
                band = settled(time, volts[d], bit, opening - guard, closing + guard, supply)
                if band is None:
                    fail("d", d, i, f"expected {bit} from {opening - guard:.3f} to {closing + guard:.3f} ps")
                else:
                    margins.append(min(opening - band[0], band[1] - closing))
                valid = launch + stage["eval_open_ps"] + stage["x_late_ps"] + guard
                reset = launch + stage["close_ps"] + stage["reset_late_ps"] + guard
                if not fast_open < opening < valid < fast_fall < reset <= next_fast:
                    fail("window", x, i, "no complete pulse and reset window")
                slots.append((opening, valid, fast_fall, reset))

            output = pulse.get("output", x)
            for pin in dict.fromkeys((x, output)):
                pulse_edges(time, volts[pin], supply, slots, bits, pin, fail)
                for i, (opening, valid, closing, reset) in enumerate(slots):
                    next_fast = gates[fast][i+1][0] if i+1 < len(launches) else time[-1]
                    band = settled(time, volts[pin], bits[i], valid, closing, supply)
                    low = settled(time, volts[pin], 0, min(reset, next_fast - guard), next_fast, supply)
                    if low is None:
                        fail("reset", pin, i, f"expected low from {reset:.3f} to {next_fast:.3f} ps")
                    elif bits[i]:
                        reset_delays.append(low[0] - launches[i] - stage["close_ps"])
                    if band is None:
                        fail("x", pin, i, f"expected {bits[i]} from {valid:.3f} to {closing:.3f} ps")
                        continue
                    if bits[i]:
                        valid_delays.append(band[0] - launches[i] - stage["eval_open_ps"])
                        high_widths.append(band[1] - band[0])
                    if index == len(stages)-1 and pin == output:
                        # Keep a zero inside this launch's window even if its wire
                        # stays low across several launches.
                        start, end = band if bits[i] else (valid, closing)
                        read_bands.append((start - launches[i], end - launches[i]))
        summaries.append(dict(stage=index, pulses=len(stage["pulses"]),
                              min_d_margin_ps=round(min(margins), 3) if margins else None,
                              max_x_delay_ps=round(max(valid_delays), 3) if valid_delays else None,
                              max_reset_delay_ps=round(max(reset_delays), 3) if reset_delays else None,
                              min_x_high_ps=round(min(high_widths), 3) if high_widths else None))
    return report_fn(meta, time, volts, read_ps, read_bands, summaries, errors, diagnostics, fail)


def measure(meta, raw_path, read_ps=None):
    """Read ngspice's complete native transient and bind the report to the samples."""
    time, volts = read_raw(raw_path, meta["stop_ps"])
    result = audit(meta, time, volts, read_ps)
    result["samples_sha256"] = payload_sha256(raw_path)
    return result
