"""Sweep fixed burst trim values on the same extracted load."""

import itertools

from surfing.burst_clock.bench import Trial
from surfing.burst_clock.generator import DEFAULT_TRIM, Trim


def map_caps(f, trim=DEFAULT_TRIM):
    return Trim(f(trim.start), tuple(map(f, trim.taps)), f(trim.select))


def quantize(step, trim=DEFAULT_TRIM):
    return map_caps(lambda v: max(step, round(v / step) * step), trim)


def cases():
    return {
        "late_reset": Trial("RAAIA", reset_pre=350),
        "nom": Trial("RAAIA"),
        "held": Trial("AARIA", hold_request=True),
        "cpu": Trial("AI", pre=750, post=485, request_ramp=570, origin=1200, reset_pre=1100),
        "ramp80": Trial(ramp=80),
        "rc20": Trial(wire_ohm=20),
        "q025": Trial(trim=quantize(0.25)),
        "q050": Trial(trim=quantize(0.5)),
        "q100": Trial(trim=quantize(1)),
        "q100_fine": Trial(trim=quantize(1), step=1),
        "q025_rc_minus": Trial(trim=map_caps(lambda v: v * 0.99, quantize(0.25)), wire_ohm=20),
        "q025_rc_plus": Trial(trim=map_caps(lambda v: v * 1.01, quantize(0.25)), wire_ohm=20),
        "cap_minus_1": Trial(trim=map_caps(lambda v: v * 0.99)),
        "cap_plus_1": Trial(trim=map_caps(lambda v: v * 1.01)),
        "cap_minus_5": Trial(trim=map_caps(lambda v: v * 0.95)),
        "cap_plus_5": Trial(trim=map_caps(lambda v: v * 1.05)),
    }


def estimate(row, prior):
    """Spend the archived dot margins on changes to the clock alone."""
    gap, width, setup, hold, read, lead, trail, drain = ([] for _ in range(8))
    output = prior["output"]
    period, high = prior["source"]["period_ps"], prior["high_ps"]
    for slot in row["active"]:
        root = slot["generator_ps"]
        rises = slot["port_ps"]
        first = root[0]
        for edges in (root, rises):
            gap.extend(abs(b - a - period) for a, b in itertools.pairwise(edges))
        high_times = slot["generator_high_ps"]
        width.extend(abs(w - high) for w in high_times)
        width.extend(abs(b - a - w - (period - high)) for a, b, w in zip(root, root[1:], high_times))
        for i in (0, 1):
            # Capture n+3 samples word n. Its setup interval spans three
            # periods. The next data can replace it after two periods.
            setup.append(output["margin_ps"]["setup"] + rises[i + 3] - rises[i] - 3 * period)
            hold.append(output["margin_ps"]["hold"] - (rises[i + 3] - rises[i + 1] - 2 * period))
            nominal = 1200 + (i + 3) * period + prior["insertion_ps"]
            offset = output["read_ps"] - (rises[i + 3] - nominal)
            lo, hi = output["common_ps"]
            read.append(min(offset - lo, hi - offset) - 20)
        a, b = slot["select_ps"]
        # Keep the same downstream delay when applying select skew.
        launch = prior["launch"]["slack_ps"]
        lead.append(
            min(launch["ext_pre"], launch["tx_pre"])
            - (a - rises[1] + period + prior["insertion_ps"] - 250)
        )
        trail.append(launch["tx_post"] + (a - rises[0] + prior["insertion_ps"] - 250))
        drain.append(b - first - 3400)
    return {
        k: round(v, 3)
        for k, v in {
            "interval": 6 - max(gap),
            "width": 6 - max(width),
            "capture_setup": min(setup),
            "capture_hold": min(hold),
            "read": min(read),
            "select_lead": min(lead),
            "select_trail": min(trail),
            "drain": min(drain),
        }.items()
    }
