"""Generate the HD boundary for four generated dot products sharing 64 operands."""

import re
from surfing.readout import routed


def arm(i):
    """Keep row nibble pairs and column bytes on adjacent latch clocks."""
    return (i % 16) // 4 if i < 32 else i // 8


def interface(split=False, spares=False):
    """Return signal-connected device lines and the local capture net for each output bit."""
    lines = []
    for j in range(8):
        lines.append(f"Xlc{j} clk 0 0 vdd vdd lc{j} clkbuf_4")
    for i in range(64):
        lines.extend(
            [
                f"Xinv{i} ext{i} 0 0 vdd vdd neg{i} clkinv_4",
                f"Xl{i} neg{i} lc{arm(i)} 0 0 vdd vdd lat{i} dlxtn_1",
                f"Xboost{i} lat{i} 0 0 vdd vdd d{i} bufinv_16",
            ]
        )
    # Reuse the exact measured clock and receiver topology for each dot.
    dot, local = routed.interface([0], True, -174, tight=True)
    clocks = []
    for k in range(4):
        for row in dot:
            if not row.startswith(("Xsp", "Xcap", "Xout")):
                continue
            name, *pins, cell = row.split()
            if split and name == "Xcap0_1b":
                # Give the second early pair its own short clock branch.
                lines.append(f"Xk{k}_caproot3 clk 0 0 vdd vdd k{k}_caproot3 clkbuf_4")
                if pins[0] != "caproot0":
                    raise ValueError("unexpected early capture topology")
                pins[0] = "caproot3"

            def endpoint(pin):
                if pin == "spine":
                    return f"spine{k}"
                if pin.startswith(("sp", "cap")):
                    return f"k{k}_{pin}"
                if match := re.fullmatch("(q|out)([0-9])", pin):
                    return f"{match[1]}{10*k+int(match[2])}"
                return pin

            lines.append(" ".join(["X" + endpoint(name[1:]), *map(endpoint, pins), cell]))
        clocks.extend(f"k{k}_{pin}" for pin in local)
        if spares:
            # Each real inverter loads one DFF clock leaf. Its output is unused.
            for i in range(6):
                leaf = f"k{k}_cap{i//2}_{i%2}"
                lines.append(f"Xk{k}_load{i} {leaf} 0 0 vdd vdd k{k}_spare{i} clkinv_2")
    return lines, clocks
