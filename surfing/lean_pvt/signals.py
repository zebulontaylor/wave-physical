"""Measure pulse shapes on the timing tree and the late carry into bit 7."""

from surfing.tile.measure import span
from surfing.tile.trace import edges, events


def clocks(d, time, signals, *, allow_runts=False):
    """Check every tap and leaf returns below 10% and reaches 90% per root."""
    roots = edges(time, signals["clk"], d["supply_v"]/2)["rise_ps"]
    pins = d["pins"]
    groups = {"root": [["clk"]], "taps": pins["spines"], "leaves": pins["leaves"]}
    stats = {}
    for group, rows in groups.items():
        pulse, reset, rise, fall, latency = [], [], [], [], []
        runts = []
        for pin in (pin for row in rows for pin in row):
            low, mid, high = [edges(time, signals[pin], d["supply_v"]*f) for f in (.1, .5, .9)]
            windows = zip(roots, low["rise_ps"], mid["rise_ps"], mid["fall_ps"],
                          low["fall_ps"], mid["peak_v"], strict=True)
            peaks = iter(zip(high["rise_ps"], high["fall_ps"], strict=True))
            last = 0
            c, x = next(peaks, (float("inf"), 0))
            for j, (root, a, b, y, z, peak) in enumerate(windows):
                if not last < a < b < y < z:
                    raise ValueError(f"Unpaired clock crossings on {pin} at {root} ps")
                # A peak rounded to five decimals can conceal a missed crossing.
                if allow_runts and c > y:
                    runts.append((peak, pin, j))
                else:
                    if not b < c < x < y:
                        raise ValueError(f"Missing full-swing pulse on {pin} at {root} ps")
                    rise.append(c-a)
                    fall.append(z-x)
                    c, x = next(peaks, (float("inf"), 0))
                latency.append(b-root)
                pulse.append(y-b)
                if last:
                    reset.append(a-last)
                last = z
            if x:
                raise ValueError(f"Extra high crossings on {pin}")
        stats[group] = dict(pulses=len(pulse), delay_ps=span(latency), width_ps=span(pulse),
                            low_10_ps=span(reset), rise_10_90_ps=span(rise),
                            fall_90_10_ps=span(fall))
        if runts:
            peak, pin, launch = min(runts)
            stats[group].update(runts=len(runts), pins_with_runt=len({p for _, p, _ in runts}),
                                worst=dict(pin=pin, launch=launch, peak_v=peak))
    return stats


def carry(d, time, signals):
    from surfing.model import Pulse, enable
    traces = {pin: edges(time, v, d["supply_v"]/2) for pin, v in signals.items()
              if pin.startswith(("n", "t", "f"))}
    source = d["source"]
    if d["name"] != "dot4" or source["words"][1] != 0xffffffff or d["graph"]["outputs"][7] != 301:
        raise ValueError("Expected the full-scale cut2 dot product")
    period = source["period_ps"]
    root = source["rise_ps"] + period
    nodes = {node["id"]: node for node in d["graph"]["nodes"]}

    def input_event(i):
        x, w, bit = events([f"t{i}", f"n{i}"], traces)[1]
        return Pulse(bit, x, w)

    rows = []
    for pin in (262, 275, 288, 301):
        node = nodes[pin]
        fast = traces[f"f{pin}"]
        value, start, duration, _ = enable(node["op"], [input_event(i) for i in node["args"]])
        if not value:
            raise ValueError(f"Expected positive carry on {pin}")
        a, b = fast["rise_ps"][1], fast["fall_ps"][1]
        # A short pulse may never reach half supply. Look from branch
        # enable until half a period later, independent of crossing count.
        end = start + period/2
        peak = max(v for t, v in zip(time, signals[f"t{pin}"], strict=True) if start <= t < end)
        times = dict(fast_rise=a-root, fast_fall=b-root, enable=start-root,
                     with_fast=min(b, start+duration)-max(a, start))
        out = traces[f"t{pin}"]
        for x, y in zip(out["rise_ps"], out["fall_ps"], strict=True):
            if start <= x < end:
                times.update(rise=x-root, width=y-x)
        rows.append(dict(pin=pin, peak_v=round(peak, 5),
                         ps={k: round(v, 3) for k, v in times.items()}))
    return rows
