"""Combine endpoint checks with pulse and internal separation bounds."""
from math import ceil, floor
import re
from screen import internals

MARGIN = 20


def physical(work, mod):
    parasitics = (work / "parasitics.rpt").read_text().splitlines()
    unmatched = parasitics[1:-1]
    if (parasitics[0] != f"Found {len(unmatched)} unannotated drivers."
            or parasitics[-1] != "Found 0 partially unannotated drivers."
            or any(not re.fullmatch(r"clkload\d+/[XY]|tie_reset/LO", s.strip()) for s in unmatched)):
        raise ValueError(f"missing parasitics in {work}")
    if ((work / "limits.rpt").read_text().strip() or "Warning:" in (work / "sta.log").read_text()):
        raise ValueError(f"inspect electrical limits and STA warnings in {work}")
    outputs, expected = set(), set()
    for name, cell in mod["cells"].items():
        pins = cell["port_directions"]
        if "Q" in pins:
            clock, = pins.keys() & {"CLK", "GATE", "CLK_N"}
            expected.add((name + "/" + clock, "(high)"))
            # dlxtp_1 characterizes the high pulse only.
            if clock != "GATE":
                expected.add((name + "/" + clock, "(low)"))
        elif name != "tie_reset":
            outputs.update(name + "/" + p for p in pins if pins[p] == "output")
    widths = {}
    for line in (work / "pulse.rpt").read_text().strip().splitlines()[3:]:
        pin, edge, required, actual, slack, _ = line.split()
        if (pin, edge) in widths or abs(float(actual) - float(required) - float(slack)) > 0.00001:
            raise ValueError("inconsistent pulse check")
        widths[pin, edge] = float(slack) * 1000
    if set(widths) != expected:
        raise ValueError(f"unexpected pulse checks {set(widths) ^ expected}")
    data = internals(work / "arrivals.tsv", outputs, MARGIN)
    bound, name = max((p["late_ps"] - p["early_ps"] + p["guard_ps"] + MARGIN, p["name"])
                      for p in data)
    caps = (work / "caps.tsv").read_text().splitlines()
    if len(caps) < 2 or not any(line.startswith("clk\t") for line in caps):
        raise ValueError(f"incomplete clock load report in {work}")
    return (dict(internal_floor_ps=bound, limiting_internal=name, internal_pins=len(data),
                 pulse_checks=len(widths), clock_cap_ff=round(sum(float(r.split()[1]) for r in caps), 3)),
            widths)


def window(rows, widths, duty, internal):
    # Integer hundredths keep exact duty-cycle boundaries inclusive.
    scales = [(round(100 * r["cycles"]), r) for r in rows]
    setup, setup_pin = max((ceil(100 * r["setup_ps"] / c), r["pin"]) for c, r in scales)
    hold, hold_pin = min((100 * r["hold_ps"] // (c - 100), r["pin"])
                         for c, r in scales if c > 100 and r["hold_ps"] is not None)
    # A falling flop re-launches the next value after the next falling edge.
    for c, r in scales:
        if c < 100:
            setup = max(setup, ceil(-100 * r["hold_ps"] / (100 - c)))
    fixed = min(r["hold_ps"] for c, r in scales if c == 100)
    pulse = max(ceil((5000 + MARGIN - slack) / (duty if edge == "(high)" else 1 - duty))
                for (_, edge), slack in widths.items())
    low = max(setup, internal, pulse)
    return dict(min_period_ps=low, setup_pin=setup_pin, max_period_ps=hold, hold_pin=hold_pin,
                pulse_floor_ps=pulse, fixed_hold_ps=fixed, feasible=(low <= hold and fixed >= 0))
