"""Route the unsigned two-bit by two-bit multiplier on the same timing spine."""

import argparse
from bisect import bisect_left, bisect_right
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.arithmetic import add2
from surfing.macro import run
from surfing.macro.route import BORDER, BUILD, Layout, SITE, WN

DEST = BUILD / "product"
STAGES = [
    [("m0", "sand", "a0", "b0"), ("m1", "sand", "a0", "b1"),
     ("m2", "sand", "a1", "b0"), ("m3", "sand", "a1", "b1")],
    [(f"u{i}", "sbuf", f"m{i}") for i in range(4)],
    [("v0", "sbuf", "u0"), ("v1", "sxor", "u1", "u2"),
     ("v2", "sand", "u1", "u2"), ("v3", "sbuf", "u3")],
    [(f"w{i}", "sbuf", f"v{i}") for i in range(4)],
    [("p0", "sbuf", "w0"), ("p1", "sbuf", "w1"),
     ("p2", "sxor", "w2", "w3"), ("p3", "sand", "w2", "w3")],
]
ROWS = [
    (25, "tx0 6 tx2 fend0 fneg0 fclk1 f0 fneg1 fclk2 f1 tx3 6 tx1"),
    (15, "-m0 -m1 fend1 fneg2 fclk3 f2 m2 m3"),
    (25, "u0 u1 f3 fneg3 fclk4 u2 u3"),
    (20, "v0 -v1 f4 fneg4 fclk5 v2 v3"),
    (3, "-rx0 w0 w1 f5 fneg5 fclk6 fend2 w2 w3 rx3"),
    (0, "p0 p1 rx1 fneg6 fclk7 fend3 fneg7 fclk8 -rx2 -p2 p3"),
]


class Multiplier(Layout):
    def __init__(self):
        base, _ = add2.deck(**run.settings("tt"))
        source = [line for line in base.splitlines() if line.startswith(("Xtx", "Xf"))]
        for i, gates in enumerate(STAGES, 1):
            for node, op, *args in gates:
                pins = [pin for net in args for pin in add2.rails(net)]
                source.append(" ".join([f"X{node}", *pins, f"f{i}", *add2.rails(node), "vdd", op]))
        source.extend(f"Xrx{i} p{i}t p{i}f clear q{i} vdd surf_rx" for i in range(4))
        super().__init__("surfing_mul2", 196*SITE + 2*BORDER, ROWS, source)


def expected(word):
    """Compute every dual-rail gate, independently checking the product at the outputs."""
    bits = {key: (word >> i) & 1 for i, key in enumerate(add2.INPUTS)}
    for gates in STAGES:
        for node, op, *args in gates:
            ones = sum(bits[k] for k in args)
            bits[node] = int(ones == 2) if op == "sand" else ones % 2
    if sum(bits[f"p{i}"] << i for i in range(4)) != (word & 3)*(word >> 2):
        raise ValueError("Incorrect partial product graph")
    return bits


def validate(trace, time, volts):
    from surfing.macro.measure import limits, live_arithmetic, overlap
    trace["name"] = "mul2"
    pins = trace["pins"]
    outputs = [f"p{i}" for i in range(4)]
    pins["outputs"] = [add2.rails(k) for k in outputs]
    pins["q"] = [f"q{i}" for i in range(4)]
    period = trace["source"]["period_ps"]
    supply = add2.PVT[trace["deck_args"]["corner"]][0]
    words = trace["source"]["words"]
    bits = [expected(w) for w in words]
    clocks = ["clk", *pins["taps"]]
    pulses = {}
    delays, widths = [], []
    for node in clocks + list(bits[0]):
        group = [node] if node in clocks else add2.rails(node)
        events = pulses[node] = add2.events(trace, group)
        if len(events) != len(words):
            raise ValueError(f"{node}: {len(events)} pulses for {len(words)} words")
        if any(max(volts[k][0], volts[k][-1]) > .1*supply for k in group):
            raise ValueError(f"{node}: startup or drain is high")
        for i, (a, b, active) in enumerate(events):
            root = 500+i*period
            wanted = node if node in clocks else group[1-bits[i][node]]
            if active != wanted or a < root or (i and events[i-1][1] >= a):
                raise ValueError(f"{node}: incorrect pulse at launch {i}")
            left, right = bisect_left(time, a), bisect_right(time, b)
            if max(volts[active][left:right], default=0) < .9*supply:
                raise ValueError(f"{node}: runt pulse at launch {i}")
            if node in outputs:
                if max(volts[group[bits[i][node]]][left:right]) > .3*supply:
                    raise ValueError(f"{node}: inactive rail high at launch {i}")
                delays.append(a-root)
                widths.append(b-a)
    dependencies = {k: ["f0"] for k in add2.INPUTS}
    dependencies.update({b: [a] for a, b in zip(clocks, clocks[1:])})
    dependencies.update({node: args for row in STAGES for node, op, *args in row})
    for i in range(len(words)):
        root = 500+i*period
        if pulses["clk"][i][:2] != (root, root+period/2):
            raise ValueError(f"Incorrect root pulse at launch {i}")
        for node, upstream in dependencies.items():
            ready = max(pulses[k][i][0] for k in upstream)
            if not 0 < pulses[node][i][0]-ready < period:
                raise ValueError(f"{node}: incorrect wave index at launch {i}")
    products = [(w & 3)*(w >> 2) for w in words]
    changes = []
    for bit, pin in enumerate(pins["q"]):
        edges = trace["edges"][pin]
        actual = sorted((stamp, int(side == "rise_ps"))
                        for side, stamps in edges.items() for stamp in stamps)
        if volts[pin][0] > .1*supply:
            raise ValueError(f"{pin}: clear failed")
        previous = 0
        for i, word in enumerate(products):
            value = (word >> bit) & 1
            if value != previous:
                root = 500+i*period
                a, v = actual.pop(0) if actual else (-1, None)
                if value != v or not pulses[f"p{bit}"][i][0] < a < root+2*period-20:
                    raise ValueError(f"{pin}: wrong transition at launch {i}")
                changes.append(a-root)
            previous = value
        if actual:
            raise ValueError(f"{pin}: extra Q transition")
    partial = overlap(trace, [f"m{i}" for i in range(4)])
    return dict(output_words=products, partial_product_overlap_ps=partial,
                old_arithmetic_high=live_arithmetic(trace, STAGES),
                overlap_ps=max(0, min(partial)),
                result_rise_ps=[round(min(delays), 3), round(max(delays), 3)],
                width_ps=[round(min(widths), 3), round(max(widths), 3)],
                result_range_v=limits(volts, [k for pair in pins["outputs"] for k in pair]),
                q_edges=len(changes), q_change_ps=[round(min(changes), 3), round(max(changes), 3)],
                q_sample_ps=2*period, q_guard_ps=20)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-layout", action="store_true")
    parser.add_argument("--remeasure", action="store_true")
    options = parser.parse_args()
    run.sweep.fetch_models()
    macro = Multiplier()
    body, report, names = run.extract.geometry(macro, DEST, options.reuse_layout or options.remeasure)
    args = run.settings("tt", name="mul2_tt")
    row, trace = run.trial(macro, body, names, args, dict(assisted=True, shift_mv=0),
                           options.remeasure, DEST, validate)
    results = run.evidence(report, [row], {row["name"]: trace})
    results["sources_sha256"]["macro/mul2.py"] = run.extract.build.digest(Path(__file__))
    add2.write_json(DEST/"mul2.json", results)
    return int(not row["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
