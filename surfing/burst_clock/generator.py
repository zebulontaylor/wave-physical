"""Emit a request-gated, finite SKY130 HD burst and operand select."""

from collections import Counter
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Trim:
    """Effective shunt capacitance in fF, including local interconnect."""

    start: float = 3.42
    taps: tuple[float, ...] = (1.43, 15.64, 3.20, 9.19, 3.53, 14.40, 4.35, 8.19, 6.68, 8, 4, 6, 3)
    select: float = 14.41

    def __post_init__(self):
        if len(self.taps) != 13 or not all(
            isfinite(v) and v > 0 for v in (self.start, self.select, *self.taps)
        ):
            raise ValueError("need positive start, select and 13 tap capacitances")


DEFAULT_TRIM = Trim()


def burst(trim=DEFAULT_TRIM, *, count=5):
    """Wire slow_clk, request and active-high reset to clk and select.

    The host supplies vdd, 0, hd.spice, latch.spice and both output loads.
    Probe v(burst_amps) for current delivered to the generator in amperes.
    """
    if type(count) is not int or not 1 <= count <= 5:
        raise ValueError("the three pulse combiners support one to five clocks")
    lines = ["Vburst vdd burst_vdd 0", "Hburst burst_amps 0 Vburst 1"]

    def gate(node, cell, inputs, cap=1):
        def net(pin):
            if pin in ("0", "slow_clk", "request", "reset", "clk", "select"):
                return pin
            return "burst_" + pin

        pins = " ".join(map(net, inputs.split()))
        lines.append(f"Xburst_{node} {pins} 0 0 burst_vdd burst_vdd {net(node)} {cell}")
        if cap:
            lines.append(f"Cburst_{node} {net(node)} 0 {cap:g}f")

    # Latch enable during the low phase, then stretch the accepted pulse so
    # the leading edge can traverse every delay stage before its own reset.
    gate("rst_n", "clkinv_2", "reset")
    gate("en", "and2_1", "request rst_n")
    gate("enq", "dlxtn_1", "en slow_clk")
    gate("g", "and2_1", "slow_clk enq")
    gate("gd", "clkdlybuf4s25_1", "g")
    gate("ng", "nor2_1", "g gd")
    for n in range(3):
        gate(f"st{n}", "clkdlybuf4s25_1", f"st{n - 1}" if n else "ng", trim.start)

    # Even taps rise, odd taps fall. Each adjacent pair overlaps once.
    gate("tap0", "nand2_1", "st2 vdd", 2)
    # Four extra stages return select low independently of the final pulse.
    taps = trim.taps[: 2 * count - 1] + trim.taps[-4:]
    for n, cap in enumerate(taps, 1):
        gate(f"d{n}", "clkdlybuf4s25_1", f"tap{n - 1}", cap)
        gate(f"tap{n}", "nand2_1", f"d{n} vdd", 1 if n % 2 else 2)
    for n in range(3):
        pins = [f"tap{k}" if k < 2 * count else "0" for k in range(4 * n, 4 * n + 4)]
        gate(f"p{n}", "a22oi_1", " ".join(pins))
    gate("q0", "nand2_1", "p0 p1")
    gate("q1", "nand2_1", "p2 vdd")
    gate("s0", "clkinv_2", "q0")
    gate("s1", "clkinv_2", "q1")
    gate("sn", "nand2_1", "s0 s1")
    gate("clk", "clkbuf_4", "sn", 0)

    # The SR latch selects the upper operand through all three drain pulses.
    gate("clr_n", "and2_1", f"rst_n tap{len(taps)}")
    gate("set_n", "clkbuf_4", "tap1", trim.select)
    gate("lq", "nand2_1", "set_n lqn")
    gate("lqn", "nand2_1", "clr_n lq")
    gate("select", "clkinv_2", "lqn", 0)
    return lines


def cells(*, count=5):
    return Counter(line.split()[-1] for line in burst(count=count) if line.startswith("X"))
