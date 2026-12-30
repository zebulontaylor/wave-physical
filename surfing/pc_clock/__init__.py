"""Generate bounded positive PC latch strobes from a rising clock edge."""

import json
from math import ceil, isfinite
from pathlib import Path

# Each endpoint is a delayed copy of the global rising edge.
WINDOWS = {
    "ack": (1000, 1700),
    "drop": (2000, 2700),
    "offer": (3500, 4200),
    "send": (5000, 6400),
    "receive": (11500, 12200),
    "decide": (30000, 30700),
    "return_word": (31000, 32400),
    "write_window": (31800, 32650),
}
ORDER = sorted((t, name, i) for name, pair in WINDOWS.items() for i, t in enumerate(pair))


def seed():
    trim = []
    last = 0
    for t, name, edge in ORDER:
        goal = t - (150 if edge else 100)
        interval = goal - last
        size = max(1, round(interval / 410))
        cap = max(1, round((interval / size - 190) / 8.5, 2))
        trim.append([cap] * size)
        last = goal
    return trim


def preset():
    """Return the measured TT settings in endpoint order."""
    fit = json.loads(Path(__file__).with_name("fit.json").read_bytes())
    if (
        fit["target_ps"] != {k: list(v) for k, v in WINDOWS.items()}
        or fit["steps"][-1]["max_error_ps"] >= 6
    ):
        raise ValueError("stale strobe settings")
    return fit["steps"][-1]["trim_ff"]


def source(trim=None):
    """Emit the clock cells connected to clk, vdd, ground and eight output pins."""
    if trim is None:
        trim = preset()
    lines = ["Vtiming vdd pt 0", "Htiming timing_amps 0 Vtiming 1"]
    taps = {}
    prev = "clk"
    for j, ((_, name, edge), segment) in enumerate(zip(ORDER, trim, strict=True)):
        if not segment or not all(isfinite(ff) and ff > 0 for ff in segment):
            raise ValueError("need one or more positive delay loads per endpoint")
        for i, ff in enumerate(segment):
            net = f"pt{j}_{i}"
            lines += [f"X{net} {prev} 0 0 pt pt {net} clkdlybuf4s25_1", f"C{net} {net} 0 {ff:g}f"]
            prev = net
        taps[name, edge] = prev
    for name in WINDOWS:
        lines += [
            f"Xpt_{name}n {taps[name, 1]} 0 0 pt pt pt_{name}n clkinv_2",
            f"Cpt_{name}n pt_{name}n 0 2f",
            f"Xpt_{name} {taps[name, 0]} pt_{name}n 0 0 pt pt {name} and2_1",
        ]
    return lines


def update(trim, edges, scale=1.0, grid=0.25):
    """Use the per-segment error to correct propagation delay on a shunt grid."""
    prev = 0
    result = []
    for segment, actual, (goal, _, _) in zip(trim, edges, ORDER, strict=True):
        error = goal - actual / scale
        target = sum(segment) + (error - prev) / 8.1
        n = len(segment)
        ticks = max(ceil(1 / grid) * n, round(target / grid))
        base, extra = divmod(ticks, n)
        result.append([grid * (base + (i * extra // n != (i + 1) * extra // n)) for i in range(n)])
        prev = error
    return result
