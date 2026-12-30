"""Shorten the clock input path for the dual-issue CPU."""

import json
from dataclasses import dataclass, replace
from math import ceil
from pathlib import Path

from surfing.burst_clock import bench, control, generator

HERE = Path(__file__).resolve().parent


def preset(path=HERE / "fit.json"):
    data = json.loads(path.read_bytes())
    if not data["passed"]:
        raise ValueError("unconverged clock setting")
    values = data["steps"][-1]["trim_ff"]
    return generator.Trim(**dict(values, taps=tuple(values["taps"])))


def short_tail(trim=None):
    """Quarter the last four selector clear loads, rounded up to whole fF."""
    base = trim or preset()
    return replace(base, taps=base.taps[:-4] + tuple(ceil(v / 4) for v in base.taps[-4:]))


def burst(trim=None):
    """Replace the three leading delay cells with one phase buffer."""
    lines = generator.burst(trim or preset())
    start, end = (
        next(i for i, s in enumerate(lines) if s.startswith(x)) for x in ("Xburst_st0 ", "Xburst_tap0 ")
    )
    if len(lines[start:end]) != 6 or not lines[end].startswith("Xburst_tap0 burst_st2 "):
        raise ValueError("input stage changed")
    return [
        *lines[:start],
        "Xburst_st2 burst_ng 0 0 burst_vdd burst_vdd burst_st2 clkbuf_4",
        lines[end - 1],
        *lines[end:],
    ]


@dataclass(frozen=True)
class Trial(bench.Trial):
    period: int = 5500

    def roots(self):
        return [self.origin + self.period * i for i in range(len(self.slots))]

    def stop(self):
        return self.origin + len(self.slots) * self.period + (900 if len(self.slots) > 1 else 0)


def fixture(trial):
    """Attach the same 203.528 fF clock and 12 fF mux loads as the 760 ps reference."""
    return (
        control.fixture(trial, True)
        .replace("\n".join(generator.burst(trial.trim)), "\n".join(burst(trial.trim)))
        .replace(".save v(burst_amps)", ".save v(burst_clr_n) v(burst_set_n) v(burst_amps)")
    )
