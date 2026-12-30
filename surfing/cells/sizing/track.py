"""Propagate a launch skew through two clocked chains and their storage receivers."""

from argparse import ArgumentParser
from bisect import bisect_left
from hashlib import sha256
import json

from match import BUILD, CORNERS, SURF, caps, cell, edges, stage, sweep, transient
from pulses.sizing import tapered
from tile.trace import events
from tree.tree import distribute

PERIOD = {"tt": 1000, "ff": 700, "ss": 3000}
DEPTH = 16
BITS = "0110"
EXTRA_FF = 10
TAPER_UM = .875


def tap_probe(corner):
    """Measure timing alone with one explicit 3 fF load per 64-slot tree."""
    supply = CORNERS[corner].volts
    period = PERIOD[corner]
    pins = [f"f{j}" for j in range(7)]
    body = [(SURF / "pulses/chain.spice").read_text(),
            sweep.source("clk", "clk 0", [300], period/2, [supply]),
            tapered(len(pins), prefix="tap", wn=TAPER_UM)]
    for j, pin in enumerate(pins):
        tree, _ = distribute(f"tap{j}", f"pr{j}_", [pin], capacity=64)
        body += [tree, f"C{pin} {pin} 0 3f"]
    time, volts = transient(corner, True, "probe", body, pins, 300+period*2+1)
    rises, widths, peaks = [], [], []
    for pin in pins:
        trace = edges(time, volts[pin], supply/2)
        rise, = trace["rise_ps"]
        fall, = trace["fall_ps"]
        peak, = trace["peak_v"]
        if rise >= fall or peak < .9*supply:
            raise ValueError(f"bad timing pulse on {pin}")
        rises.append(rise)
        widths.append(round(fall-rise, 3))
        peaks.append(peak)
    return dict(rise_ps=rises, width_ps=widths, peak_v=peaks)


def bench(corner, sized):
    period, vdd = PERIOD[corner], CORNERS[corner].volts
    roots = [300+j*period for j in range(len(BITS))]
    sources = sweep.source("clk", "clk 0", roots, period/2, [vdd]*len(roots))
    # BITS = 0110. Switch the D input one fifth of a cycle before the root.
    sources += sweep.source("data", "data 0", [roots[1]-period/5], 2*period, [vdd])
    lines = [(SURF/"io/io.spice").read_text(), (SURF/"pulses/chain.spice").read_text(),
             sources, f"Vclear clear 0 PWL(0 {vdd} 100p {vdd} 130p 0)",
             tapered(DEPTH+1, prefix="tap", wn=TAPER_UM)]
    nodes = ["clk", "qa", "qb"]
    for j in range(DEPTH+1):
        leaves = [f"{side}f{j}" for side in "ab"]
        if j == 1:
            leaves += ["afcopy", "bfcopy"]
        tree, _ = distribute(f"tap{j}", f"tree{j}_", leaves, capacity=64, tx=j == 0)
        lines.append(tree)
        nodes.extend(leaves)
    for side, extra in zip("ab", [0, EXTRA_FF]):
        lines.append(f"Xtx{side} data {side}f0 {side}0t {side}0f vdd surf_tx")
        lines.extend(caps(side+"0", 1+extra))
        # Like a tile input, each transmitter drives two real first-level loads.
        lines.append(cell(sized, side+"copy", "sbuf", [side+"0"], side+"fcopy", side+"copy"))
        lines.extend(caps(side+"copy", 6))
        nodes.extend(side+"copy"+r for r in "tf")
        for j in range(DEPTH+1):
            name = f"{side}{j}"
            nodes.extend(name+r for r in "tf")
            if j:
                lines.append(cell(sized, name, "sbuf", [f"{side}{j-1}"], f"{side}f{j}", name))
                lines.extend(caps(name, 3 if j == DEPTH else 1))
        lines += [f"Xrx{side} {side}{DEPTH}t {side}{DEPTH}f clear q{side} vdd surf_rx",
                  f"Cq{side} q{side} 0 6f"]
    stop = roots[-1] + 5*period//2 + 1
    time, signals = transient(corner, sized, "track", lines, nodes, stop)
    traces = {pin:edges(time, value, vdd/2) for pin,value in signals.items()}
    if traces["clk"]["rise_ps"] != roots:
        raise ValueError("unexpected root clock edges")
    for pin, record in traces.items():
        if pin in ("qa", "qb"):
            continue
        if (len(record["rise_ps"]) != len(record["fall_ps"]) or
                min(record["peak_v"], default=vdd) < .9*vdd or
                max(signals[pin][0], signals[pin][-1]) > .1*vdd):
            raise ValueError(f"runt or incomplete event on {pin}")
        if pin[1] == "f" and len(record["rise_ps"]) != len(BITS):
            raise ValueError(f"lost clock event on {pin}")
    phases, margins = {}, {}
    for side in "ab":
        phases[side] = []
        for k in ["copy", *range(DEPTH+1)]:
            pair = [f"{side}{k}{r}" for r in "tf"]
            data = events(pair, traces)
            if "".join(str(e[2]) for e in data) != BITS:
                raise ValueError(f"wrong or missing pulse on {pair}: {data}")
            fast = traces[f"{side}f{k}"]["rise_ps"]
            values = []
            end = 0
            for (rise, width, bit), reference in zip(data, fast, strict=True):
                start = bisect_left(time, rise)
                if not any(max(signals[p][i] for p in pair) < .1*vdd for i in range(end, start)):
                    raise ValueError(f"missing reset before {rise} on {pair}")
                if abs(rise-reference) >= period/2:
                    raise ValueError(f"wrong launch on {pair} at {rise}")
                end = bisect_left(time, rise+width)
                values.append(round(rise-reference, 3))
            if k != "copy":
                phases[side].append(values)
        q = signals["q"+side]
        margins[side] = []
        for root, bit in zip(roots, BITS, strict=True):
            read = root+2*period
            right = bisect_left(time, read)
            left = right-1
            def valid(i):
                return q[i] >= .9*vdd if bit == "1" else q[i] <= .1*vdd
            if not (valid(left) and valid(right)):
                raise ValueError(f"{side} stored the wrong bit at {read} ps")
            while left and valid(left-1):
                left -= 1
            while right+1 < len(time) and valid(right+1):
                right += 1
            margins[side].append([round(read-time[left], 3), round(time[right]-read, 3)])
    skew = [[round(b-a, 3) for a,b in zip(x,y,strict=True)]
            for x,y in zip(phases["a"], phases["b"], strict=True)]
    stem = ("sized" if sized else "base") + "_track"
    digest = sha256((BUILD/corner/f"{stem}.sp").read_bytes()).hexdigest()
    return dict(period_ps=period, phase_ps=phases, skew_ps=skew, stable_ps=margins,
                deck_sha256=digest)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--corner", choices=CORNERS, action="append")
    parser.add_argument("--base", action="store_true")
    parser.add_argument("--probe-only", action="store_true")
    args = parser.parse_args()
    sweep.fetch_models()
    variant = "base" if args.base else "sized"
    for corner in args.corner or CORNERS:
        stage(BUILD/corner, corner)
        if not args.base or args.probe_only:
            probe = tap_probe(corner)
            file = BUILD / corner / "sized_probe.json"
            file.write_text(json.dumps(probe, indent=2, allow_nan=False)+"\n")
        if args.probe_only:
            continue
        result = bench(corner, not args.base)
        file = BUILD/corner/f"{variant}_track.json"
        file.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
        skew = result["skew_ps"]
        print(corner, variant, skew[0], skew[10], skew[-1], flush=True)


if __name__ == "__main__":
    main()
