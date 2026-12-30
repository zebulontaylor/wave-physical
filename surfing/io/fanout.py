"""Compare a shared transmitter with binary copy trees on the same four-bit leaf."""

from argparse import ArgumentParser
from bisect import bisect_left
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing import sweep
from surfing.io.boundary import CORNERS, SURF, dual_times, edges, interval, pulse_times, source
from surfing.layout.deck import remap, shared as shared_models
from surfing.pulses.chain import spine
from surfing.pulses.sizing import tapered
from surfing.tile.shared import stage
from surfing.tree.tree import MET2, distribute

BUILD = sweep.BUILD / "io/fanout"
LIBRARY = ("io/io.spice", "io/fanout.spice", "pulses/chain.spice", "cells/dual.spice")
LAYOUT = ("layout/rails.spice", "layout/support.spice", "layout/fanout.spice")
WORDS = (0, 15, 15, 3, 12, 5)
STEP = {"tt": 5, "ff": 3, "ss": 14}
TAPERED_PERIOD = {"tt": 850, "ff": 600, "ss": 2600}


def deck(corner, copies, shared, period, wire_um=0, extracted=False, *, taper=False):
    c = CORNERS[corner]
    roots = [200 + i * period for i in range(len(WORDS))]
    stop = roots[-1] + 2 * c.period + 1
    layers = 0 if shared else {2: 1, 4: 2}[copies]
    depth = layers + 2
    if taper and not shared:
        raise ValueError("only shared TXs use the 15-tap timing profile")
    includes = ("layout.spice",) if extracted else ("and.spice", *LIBRARY)
    body = [
        "SKY130 launch to AND",
        ".option scale=1u klu",
        f".temp {c.temp}",
        ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
        '.include "models.spice"',
        *(f'.include "{Path(p).name}"' for p in includes),
        f"Vdd vdd 0 {c.v}",
        source("clk", 0, [(r + a, x) for r in roots for a, x in ((0, 1), (period / 2, 0))], c.v),
        tapered(15, prefix="p") if taper else spine(depth, prefix="p", short=True, wn=0.95),
    ]
    for i in range(4):
        body.append(
            source(
                f"d{i}",
                0,
                [(r - period // 5, (w >> i) & 1) for w, r in zip(WORDS, roots) if r > roots[0]],
                c.v,
            )
        )
    pins, trees = [], []
    for level in range(depth):
        size = 4 * copies if level == depth - 1 else 4 * 2**level
        pins.append([f"m{level}_{i}" for i in range(size)])
        text, counts = distribute(f"p{level}", f"b{level}_", pins[level], 64, tx=level == 0)
        body.append(text)
        trees.append(counts)

    if taper:
        # Match the extra loaded taps of the 15-level timing measurement.
        for j in range(depth, 15):
            branch, counts = distribute(f"p{j}", f"b{j}_", [f"stub{j}"], 64)
            body.extend([branch, f"Cstub{j} stub{j} 0 3f"])
            trees.append(counts)

    # Four TXs on one physical launch leaf. In each copy, two A bits
    # cross two B bits, so every input drives exactly two ANDs.
    nodes = [n for group in pins for n in group]
    probes = ["i(vclk)", "i(vdd)"]
    pairs = {}

    def rails(label, bits, drivers, level, long=False):
        pairs[label] = dict(bits=bits, drivers=drivers, level=level)
        nodes.extend(label + pin for pin in ("t", "f"))
        if drivers:
            nodes.extend(f"x{label}.{pin}" for pin in ("gt", "gf", "xt.pre", "xf.pre"))
        outputs = []
        for pol in "tf":
            net = label + pol
            if long and wire_um:
                cap = MET2[1] * wire_um / 2
                body.extend(
                    [
                        f"C{net}a {net}src 0 {cap}f",
                        f"C{net}b {net} 0 {cap}f",
                        f"R{net} {net}src {net} {MET2[0] * wire_um}",
                    ]
                )
                outputs.append(net + "src")
            else:
                # Approximate one or two downstream loads plus a 1 fF wire.
                cap = (6 if label == "y0" else 12) if level == depth - 1 else 1
                body.append(f"C{net} {net} 0 {cap}f")
                outputs.append(net)
        return " ".join(outputs)

    bank = []
    for i in range(4):
        body.append(f"Vlaunch{i} {pins[0][i]} g{i} 0")
        probes.extend([f"i(vlaunch{i})", f"i(vd{i})"])
        count = copies if shared else 1
        bank.append([f"u{i}_{j}" for j in range(count)])
        outputs = " ".join(
            rails(
                label, "".join(str(w >> i & 1) for w in WORDS), [], 0, i == 0 and j == 0 and shared
            )
            for j, label in enumerate(bank[-1])
        )
        cell = f"surf_tx{copies}" if shared else "surf_tx"
        body.append(f"Xtx{i} d{i} g{i} {outputs} vdd {cell}")
    for level in range(1, layers + 1):
        count = 2**level
        for i in range(4):
            new = []
            for j in range(count):
                parent = bank[i][j // 2]
                label = f"r{level}_{i}_{j}"
                outputs = rails(
                    label,
                    pairs[parent]["bits"],
                    [parent],
                    level,
                    i == 0 and j == 0 and level == layers,
                )
                fast = pins[level][i * count + j]
                body.append(f"X{label} {parent}t {parent}f {fast} {outputs} vdd sbuf")
                new.append(label)
            bank[i] = new
    for j in range(copies):
        for a in range(2):
            for b in range(2, 4):
                idx = 4 * j + 2 * a + b - 2
                label = f"y{idx}"
                at, bt = bank[a][j], bank[b][j]
                bits = "".join(str((w >> a) & (w >> b) & 1) for w in WORDS)
                outputs = rails(label, bits, [at, bt], depth - 1)
                body.append(f"X{label} {at}t {at}f {bt}t {bt}f {pins[-1][idx]} {outputs} vdd sand")
    vectors = [f"v({name})" for name in nodes] + probes
    for start in range(0, len(vectors), 20):
        body.append(".save " + " ".join(vectors[start : start + 20]))
    step = STEP[corner]
    body.extend(
        [
            ".control",
            "set num_threads=1",
            "set wr_singlescale",
            "set numdgt=10",
            f"tran {step}p {stop}p 0 {step}p",
            "wrdata trace.dat " + " ".join(vectors),
            "quit",
            ".endc",
            ".end",
            "",
        ]
    )
    text = "\n".join(body)
    if extracted:
        text = remap(text).replace("xt.pre", "xt_pre").replace("xf.pre", "xf_pre")
    return text, dict(
        nodes=nodes + probes,
        pins=pins,
        pairs=pairs,
        roots=roots,
        stop=stop,
        trees=trees,
        extracted=extracted,
    )


def simulate(corner, label, text, meta):
    dest = BUILD / corner
    stage(dest, corner)
    if meta["extracted"]:
        cells = "\n".join((SURF / path).read_text() for path in LAYOUT)
        (dest / "layout.spice").write_text(shared_models(cells))
    else:
        for lib in LIBRARY:
            (dest / Path(lib).name).write_bytes((SURF / lib).read_bytes())
    deck, log = dest / f"{label}.sp", dest / f"{label}.log"
    data = dest / "trace.dat"
    data.unlink(missing_ok=True)
    deck.write_text(text)
    subprocess.run(
        ["ngspice", "-n", "-b", deck.name, "-o", log.name],
        cwd=dest,
        check=True,
        stdout=subprocess.DEVNULL,
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
    )
    if any(s in log.read_text().lower() for s in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {log}")
    return read(corner, meta)


def read(corner, meta):
    data = BUILD / corner / "trace.dat"
    times, traces = [], {n: [] for n in meta["nodes"]}
    scales = [1 if n.startswith("i(") else CORNERS[corner].v for n in traces]
    with data.open() as stream:
        for line in stream:
            stamp, *row = map(float, line.split())
            times.append(stamp * 1e12)
            if not all(map(math.isfinite, row)):
                raise ValueError("nonfinite sample")
            for values, v, scale in zip(traces.values(), row, scales, strict=True):
                values.append(v / scale)
    if not times or abs(times[-1] - meta["stop"]) > 0.001:
        raise ValueError(f"truncated transient in {data}")
    return times, traces


def charge(t, current, sign=1, positive=True):
    """Integrate A × ps in fC. Use positive charge for a capacitive input."""
    samples = [max(sign * x, 0) if positive else sign * x for x in current]
    return sum((b - a) * (x + y) * 500 for a, b, x, y in zip(t, t[1:], samples, samples[1:])) / len(
        WORDS
    )


def slews(t, y, name):
    """Measure full active pulses even when the inactive assist crosses 20%."""
    low, mid, high = (edges(t, y, level) for level in (0.2, 0.5, 0.8))
    rise, fall = [], []
    for stamp, bit in mid:
        start, end = (low, high) if bit else (high, low)
        before = [a for a, b in start if b == bit and a < stamp]
        after = [a for a, b in end if b == bit and a > stamp]
        if not before or not after:
            raise ValueError(f"incomplete edge on {name}")
        (rise if bit else fall).append(after[0] - before[-1])
    return rise, fall


def measure(corner, period, meta, time, tr):
    roots, trees = meta["roots"], meta["trees"]
    controls = {}
    for group in meta["pins"]:
        for pin in group:
            controls[pin] = pulse_times(time, tr[pin], len(WORDS), pin)
    arrivals = {n: dual_times(time, tr, n, s["bits"]) for n, s in meta["pairs"].items()}

    def pins(level):
        return [n for n, s in meta["pairs"].items() if s["level"] == level]

    def timing(names):
        widths, rise, fall = [], [], []
        for n in names:
            if n in arrivals:
                events, waves = arrivals[n], (n + "t", n + "f")
            else:
                events, waves = controls[n], (n,)
            widths.extend(b - a for a, b in events)
            for w in waves:
                u, v = slews(time, tr[w], w)
                rise.extend(u)
                fall.extend(v)
        return dict(
            width_ps=interval(widths), rise20_80_ps=interval(rise), fall80_20_ps=interval(fall)
        )

    def reset(names):
        margins = []
        for name in names:
            state = [tr[f"x{name}.{p}"] for p in ("gt", "gf", "xt.pre", "xf.pre")]
            for i, (r, _) in enumerate(arrivals[name]):
                if i + 1 == len(WORDS):
                    end = meta["stop"]
                else:
                    end = min(arrivals[n][i + 1][0] for n in meta["pairs"][name]["drivers"])
                j = bisect_left(time, end) - 1
                start = bisect_left(time, r)
                while (
                    j >= start
                    and max(tr[name + "t"][j], tr[name + "f"][j]) <= 0.1
                    and min(s[j] for s in state) >= 0.9
                ):
                    j -= 1
                if j == bisect_left(time, end) - 1:
                    raise ValueError(f"no recovery {name} wave {i}")
                if i + 1 < len(WORDS):
                    margins.append(end - time[j + 1])
        return round(min(margins), 3)

    launch = meta["pins"][0]
    fast = meta["pins"][-1]
    level = len(meta["pins"]) - 1
    data = pins(level - 1)
    outputs = pins(level)
    root_to_launch = [a - r for n in launch for (a, _), r in zip(controls[n], roots, strict=True)]
    d_hold = min(
        roots[i + 1] - period // 5 - controls[n][i][1]
        for n in launch
        for i in range(len(roots) - 1)
    )
    if d_hold <= 0:
        raise ValueError("d changed during launch")
    delay, skew, overlap, phase, latency, output_delay = [], [], [], [], [], []
    for n, marker in zip(outputs, fast, strict=True):
        for i, (a, b) in enumerate(arrivals[n]):
            x, y = [arrivals[d][i] for d in meta["pairs"][n]["drivers"]]
            first, last = sorted((x[0], y[0]))
            if first <= roots[i] or a <= last:
                raise ValueError(f"misaligned event on {n}")
            skew.append(last - first)
            overlap.append(min(x[1], y[1]) - last)
            phase.append(last - controls[marker][i][0])
            latency.append(a - roots[i])
            output_delay.append(a - last)
    if min(overlap) <= 0:
        raise ValueError("disjoint inputs")
    for i in range(4):
        prefix = f"r{level - 1}_{i}_" if level > 1 else f"u{i}_"
        for n in (n for n in data if n.startswith(prefix)):
            delay.extend(
                a - b for (a, _), (b, _) in zip(arrivals[n], controls[launch[i]], strict=True)
            )
    return dict(
        launch=timing(launch),
        root_to_launch_ps=interval(root_to_launch),
        d_hold_ps=round(d_hold, 3),
        launch_to_data_ps=interval(delay),
        data=timing(data),
        fast=timing(fast),
        input_skew_ps=interval(skew),
        input_overlap_ps=interval(overlap),
        data_minus_fast_ps=interval(phase),
        and_delay_ps=interval(output_delay),
        root_to_and_ps=interval(latency),
        output=timing(outputs),
        min_recovery_margin_ps=reset([n for n, s in meta["pairs"].items() if s["drivers"]]),
        root_charge_fc=round(charge(time, tr["i(vclk)"], -1), 3),
        launch_charge_fc=interval(charge(time, tr[f"i(vlaunch{i})"]) for i in range(4)),
        input_charge_fc=interval(charge(time, tr[f"i(vd{i})"], -1) for i in range(4)),
        supply_pj=round(charge(time, tr["i(vdd)"], -1, False) * CORNERS[corner].v / 1000, 4),
        timing_wire_ff=round(sum(x["wire_ff"] for x in trees), 3),
        timing_padding_ff=round(sum(x["padding_ff"] for x in trees), 3),
        and_events=len(WORDS) * len(outputs),
    )


def cases():
    for shared in (True, False):
        for key, c in CORNERS.items():
            for n in (4, 2):
                yield key, n, shared, c.period, 0, False
        for wire in (40, 140, 440):
            yield "tt", 4, shared, 1000, wire, False
        for period in (550, 350):
            yield "tt", 4, shared, period, 0, False
        for n in (4, 2):
            yield "tt", n, shared, 1000, 0, True


def run(case, *, taper=False):
    corner, n, shared, period, wire, extracted = case
    label = f"{'shared' if shared else 'tree'}{n}_{period}_{wire}"
    if extracted:
        label += "_layout"
    if taper:
        label += "_taper"
    text, meta = deck(*case, taper=taper)
    t, tr = simulate(corner, label, text, meta)
    row = dict(
        corner=corner,
        pairs=n,
        shared=shared,
        period_ps=period,
        wire_um=wire,
        extracted=extracted,
        deck_sha256=sha256(text.encode()).hexdigest(),
    )
    try:
        row.update(measure(corner, period, meta, t, tr))
    except ValueError as exc:
        row["reject"] = str(exc)
        row["and_rises"] = sum(b for n in tr if n.startswith("y") for _, b in edges(t, tr[n]))
        row["launch_rises"] = sum(b for n in meta["pins"][0] for _, b in edges(t, tr[n]))
    (BUILD / corner / f"{label}.json").write_text(json.dumps(row, indent=2, allow_nan=False) + "\n")
    print(corner, label, row.get("reject", row.get("root_to_and_ps")), flush=True)
    return row


def hashes():
    return {
        p: sha256((SURF / p).read_bytes()).hexdigest()
        for p in (
            "io/fanout.py",
            "io/boundary.py",
            "models.sha256",
            "and.spice",
            "sweep.py",
            "tile/shared.py",
            "pulses/chain.py",
            "pulses/sizing.py",
            "tree/tree.py",
            *LIBRARY,
            "layout/deck.py",
            *LAYOUT,
        )
    }


def report(rows):
    version = subprocess.check_output(["ngspice", "-v"], text=True)
    return dict(
        source_sha256=hashes(),
        revision=sweep.REV,
        ngspice=next(s.split()[1] for s in version.splitlines() if "ngspice-" in s),
        words=WORDS,
        step_ps=STEP,
        cases=rows,
    )


def trials(study):
    for case in cases():
        corner, n, shared, period, wire, extracted = case
        nominal = shared and period == CORNERS[corner].period and not wire and not extracted
        if study == "comparison" and not nominal or study == "fanout" and nominal:
            yield case
        if study == "tapered" and nominal:
            yield corner, n, True, TAPERED_PERIOD[corner], 0, False


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("study", choices=["fanout", "comparison", "tapered"])
    study = parser.parse_args().study
    sweep.fetch_models()
    start = hashes()
    rows = [run(case, taper=study == "tapered") for case in trials(study)]
    if start != hashes():
        raise ValueError("changed sources during characterization")
    dest = BUILD / f"{study}.json"
    dest.write_text(json.dumps(report(rows), indent=2, allow_nan=False) + "\n")
    print(dest)


if __name__ == "__main__":
    main()
