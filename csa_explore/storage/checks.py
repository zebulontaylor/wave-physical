"""Resolve setup, hold and reopening on every capture path."""
from math import ceil, floor
import re
from limits import MARGIN


def values(triple):
    return [float(v) * 1000 for v in triple.split(":")]


def check_constraints(work, mode, duty, period, *, digital=False):
    mode = "latch" if mode.startswith("latch") else mode.removesuffix("pad")
    times = {pin: [float(x) * 1000 for x in vals] for pin, *vals in
             (line.split() for line in (work / "arrivals.tsv").read_text().splitlines())}
    sdf = (work / "arcs.sdf").read_text()
    if "(TIMESCALE 1ns)" not in sdf:
        raise ValueError("unexpected SDF units")
    cells = dict(re.findall(r"\(INSTANCE (\w+)\)(.*?)\n \)", sdf, re.S))
    rows = []

    def add(inst, edge, cycles, early, late, clock, label):
        # The setup and hold tables use the late and early slews respectively.
        cpin = clock.split("/")[1]
        falling = cpin != "CLK"
        check = f"({'neg' if edge else 'pos'}edge D) ({'neg' if falling else 'pos'}edge {cpin})"
        setup = values(cells[inst].split("SETUP " + check + " (")[1].split(")")[0])[-1]
        hold = values(cells[inst].split("HOLD " + check + " (")[1].split(")")[0])[0]
        if digital:
            # The gate model samples D exactly at the edge, even for negative checks.
            setup, hold = max(0, setup), max(0, hold)
        ref = 5000 if falling else 0
        latency = times[clock][int(falling)] - ref
        required = ceil(late - latency) + ceil(setup) + MARGIN
        # For latch data the hold check is handled by the reopening path.
        available = None if early is None else floor(early - latency) - ceil(hold) - MARGIN
        rows.append(dict(path=label, pin=inst + "/D:" + ("fall" if edge else "rise"),
                         cycles=cycles, setup_ps=required, hold_ps=available,
                         setup_slack_ps=cycles * period - required,
                         hold_slack_ps=None if early is None else available - (cycles - 1) * period))

    for bit in range(10):
        store, output = f"store_{bit}", f"_{502+bit}_"
        high = bit >= 4
        for edge in (0, 1):
            early, late = times[output + "/D"][edge::2]
            if store not in cells:
                add(output, edge, 2, early, late, output + "/CLK", "wave")
                continue
            pin = {"fall": "CLK_N", "latch": "GATE"}.get(mode, "CLK") if high else "CLK"
            clock = store + "/" + pin
            first, last = times[store + "/D"][edge::2]
            add(store, edge, 1 + duty if high else 1, first, last, clock, "high" if high else "low")
            if high and mode == "latch":
                def arc(text, start):
                    match = re.search(re.escape(start) + r" \(([^)]+)\) \(([^)]+)\)", text)
                    return values(match[edge+1])

                wire = arc(sdf, f"INTERCONNECT {store}/Q {output}/D")
                gate = arc(cells[store], "IOPATH GATE Q")
                data = arc(cells[store], "IOPATH D Q")
                # When the latch reopens, include data changing right at the edge.
                add(output, edge, 1, times[clock][0] + min(gate[0], data[0]) + wire[0],
                    times[clock][2] + gate[-1] + wire[-1], output + "/CLK", "open")
                add(output, edge, 2, None, last + data[-1] + wire[-1], output + "/CLK", "through")
            else:
                ref = 5000 if high else 0
                add(output, edge, 1 - duty if high else 1, early - ref, late - ref,
                    output + "/CLK", "output")
    return rows
