"""Simulate the two-bit adder with extracted transistors and capacitances on every cell."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parents[1]
BUILD = SURF.parent / "build/surfing/cells/extracted"
sys.path.insert(0, str(SURF.parent))
from surfing import sweep
from surfing.arithmetic import add2
from surfing.layout import deck
from surfing.tile.shared import stage
from surfing.tile.trace import read_raw, payload_sha256

EXPECTED_FAILURES = {
    "tt_550": "q2: invalid level at launch 1",
    "tt_375": "q1: invalid level at launch 1",
    "tt_350": "f1: runt at launch 1",
}


def library(offset_mv):
    """Perturb the magnitude of every transmitter threshold, holding other cells fixed."""
    files = ("rails", "majority", "support")
    text = "\n".join((SURF / f"layout/{name}.spice").read_text() for name in files)
    lines = []
    tx = False
    count = 0
    for line in deck.shared(text).splitlines():
        if line.startswith(".subckt "):
            tx = line.split()[1] == "surf_tx"
        if tx and line.startswith("M"):
            sign = -1 if "__pfet_" in line else 1
            line += f" delvto={sign*offset_mv}m"
            count += 1
        lines.append(line)
    if count != 18:
        raise ValueError("unexpected extracted transmitter")
    return "\n".join(lines)


def make_deck(corner="tt", footer=False, assisted=True, offset_mv=0, period=475,
              step=3.731, words=None):
    words = add2.WORDS if words is None else words
    stem = (f"{corner}_{'tail' if footer else 'orig'}_{int(assisted)}_"
            f"{offset_mv}_{period}_0.8_{step}_{len(words)}_0")
    args = dict(corner=corner, name=stem, period=period, delay=0, width=0, step=step,
                words=words, links=0, tap_options=dict(wn=.8), boundary=True, shared=True)
    original, stop = add2.deck(**args)
    lines = []
    cells = 0
    for line in deck.remap(original).splitlines():
        # Substitute the fixed-size extracted devices for all schematic includes.
        if line.startswith(".include"):
            if line.endswith('/models.spice"'):
                lines.extend([line, library(offset_mv)])
            continue
        if line.startswith("X") and line.split()[-1] in ("smaj", "sxor", "sand", "sbuf"):
            pins = line.split()
            if footer and pins[-1] == "smaj":
                pins[-1] = "smaj_footer"
            if not assisted:
                # The first tap still launches every word at the transmitter.
                pins[-5] = "0"
            line = " ".join(pins)
            cells += 1
        lines.append(line)
    if cells != 11:
        raise ValueError("unexpected number of arithmetic cells")
    return "\n".join(lines)+"\n", stop, args


def metrics(settings):
    """Use the schematic adder's arithmetic, pulse-order and latch checks unchanged."""
    body, stop, args = make_deck(**settings)
    stem = args["name"]
    if (BUILD / f"{stem}.sp").read_text() != body:
        raise ValueError(f"stale deck for {stem}")
    raw = BUILD / f"{stem}.raw"
    t, samples = read_raw(raw, stop)
    report = add2.trace(args, t, samples)
    result = dict(settings=settings, deck_sha256=sha256(body.encode()).hexdigest(),
                  raw_sha256=payload_sha256(raw))
    try:
        result.update(add2.measure(report, t, samples))
    except ValueError as err:
        result["failure"] = str(err)
    roots = report["edges"]["clk"]["rise_ps"]
    times, widths = {}, {}
    for node in (*report["pins"]["taps"], *add2.expected(0, 0)):
        rails = [node] if node.startswith("f") else add2.rails(node)
        pulses = add2.events(report, rails)
        if len(pulses) != len(roots):
            result.setdefault("count_errors", {})[node] = len(pulses)
            continue
        times[node] = [round(a-root, 4) for root, (a, _, _) in zip(roots, pulses, strict=True)]
        if node in (*add2.OUTPUTS, *add2.INPUTS, "lo", "cy"):
            widths[node] = [round(b-a, 4) for a, b, _ in pulses]
    result["rise_ps"] = times
    result["pulse_width_ps"] = widths
    if "count_errors" not in result:
        result["input_overlap_ps"] = intersection(result, add2.INPUTS)
    # A correct center sample can conceal the loss of hold time to the next word.
    supply = add2.PVT[args["corner"]][0]
    center, swings = [], []
    for root, word in zip(roots, args["words"], strict=True):
        at = root + args["period"]*2
        target = (word & 3) + (word >> 2)
        value = 0
        for b in range(3):
            q = samples[f"q{b}"]
            i = bisect_left(t, at)
            level = q[i-1] + (q[i]-q[i-1]) * (at-t[i-1]) / (t[i]-t[i-1])
            if level >= supply/2:
                value |= 1 << b
            interval = q[bisect_right(t, at-20)-1:bisect_left(t, at+20)+1]
            swings.append(min(interval) if target >> b & 1 else supply-max(interval))
        center.append(value)
    result["sampled_words"] = center
    result["min_guard_swing_v"] = round(min(swings), 5)
    return result


def intersection(case, next_nodes):
    """Shortest common high interval of outputs n and upstream pulses n+1."""
    when = case["rise_ps"]
    period = case["settings"].get("period", 475)
    overlap = []
    for i in range(len(when["s0"])-1):
        edges = []
        for j, names in enumerate([add2.OUTPUTS, next_nodes]):
            for pin in names:
                start = j*period+when[pin][i+j]
                edges.append((start, start+case["pulse_width_ps"][pin][i+j]))
        overlap.append(min(b for _, b in edges)-max(a for a, _ in edges))
    return round(max(0, min(overlap)), 4)


def simulate(settings):
    body, _, args = make_deck(**settings)
    stem = args["name"]
    stage(BUILD / args["corner"], args["corner"])
    (BUILD / f"{stem}.sp").write_text(body)
    raw, log = BUILD / f"{stem}.raw", BUILD / f"{stem}.log"
    raw.unlink(missing_ok=True)
    subprocess.run(["ngspice", "-n", "-b", f"{stem}.sp", "-o", log.name],
                   cwd=BUILD, stdout=subprocess.DEVNULL, check=True,
                   env={**os.environ, "OPENBLAS_NUM_THREADS": "1"})
    if any(s in log.read_text().lower() for s in ("warning", "error", "aborted")):
        raise RuntimeError(f"check {log}")
    return metrics(settings)


def spread(cases, mode, fine):
    """Largest rise shift in ps across matched launches, grouped by logic level."""
    suffix = "_fine" if fine else ""
    a, b = (cases[f"tt_{mode}_{m}{suffix}"]["rise_ps"] for m in (-50, 50))
    layers = [add2.INPUTS, *[[gate[0] for gate in row] for row in add2.stages(0)]]
    return [round(max(abs(x-y) for k in nodes for x, y in zip(a[k], b[k], strict=True)), 4)
            for nodes in layers]


def trials():
    yield "tt_550", dict(period=550)
    yield "tt", dict(period=475)
    yield "tt_400", dict(period=400)
    yield "tt_375", dict(period=375)
    yield "tt_350", dict(period=350)
    yield "tt_footer", dict(period=475, footer=True)
    yield "ff", dict(corner="ff", period=300, step=2.451)
    yield "ss", dict(corner="ss", period=1400, step=10.871)
    for flag in (True, False):
        for mv in (-50, 50):
            key = f"tt_{'on' if flag else 'off'}_{mv}"
            trial = dict(period=475, assisted=flag, offset_mv=mv, words=[7]*4)
            yield key, trial
            yield key+"_fine", dict(trial, step=3.731/4)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="run just these cases")
    parser.add_argument("--review", action="store_true", help="remeasure an existing set of raw traces")
    args = parser.parse_args()
    tests = dict(trials())
    for key in args.names:
        if key not in tests:
            parser.error(f"unknown case {key}, choose from {', '.join(tests)}")
    if not args.review:
        sweep.fetch_models()
    cases = {}
    for key in args.names or tests:
        cases[key] = (metrics if args.review else simulate)(tests[key])
        print(key, cases[key].get("failure", "pass"), flush=True)
    file = BUILD / ("subset.json" if args.names else "results.json")
    file.write_text(json.dumps(cases, indent=2, allow_nan=False)+"\n")
    if not args.names:
        for mode in ("on", "off"):
            print(mode, "nominal step", spread(cases, mode, False), "fine", spread(cases, mode, True))
    for name, result in cases.items():
        expected = EXPECTED_FAILURES.get(name)
        actual = result.get("failure")
        matches = actual is None if expected is None else actual and actual.startswith(expected)
        if not matches:
            raise SystemExit(f"unexpected result for {name}, see {file}")


if __name__ == "__main__":
    main()
