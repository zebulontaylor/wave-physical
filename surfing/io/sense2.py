"""Exercise one receiver geometry at all corners with measured terminal pulses."""

from argparse import ArgumentParser
from bisect import bisect_left
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing import sweep
from surfing.io import aperture as ss
from surfing.io.boundary import CORNERS, edges, interval, measure_changes, source
from surfing.layout.deck import shared
from surfing.tile.shared import stage
from surfing.tile.trace import payload_sha256, read_raw

OUT = ss.BUILD / "sense2"
SHAPES = ss.HERE / "terminal.json"
# Widths span the lower guard and the observed waveforms. The first gap
# in each row is a short recovery control at the narrowest width.
GRID = {
    "tt": ([110, 120, 145, 180, 215], [160, 300, 500]),
    "ff": ([70, 80, 95, 115, 135], [110, 200, 340]),
    "ss": ([350, 370, 425, 464, 560, 650], [450, 1200, 1800]),
}
LOADS = ((6, 1.0), (3, 0.75), (9, 1.25))
SHIFTS = ((-25, True), (25, False), (0, False), (25, True), (-25, False))


def extract(corner):
    name = "dot4" if corner == "tt" else f"dot4_{corner}"
    dot = json.loads((ss.SURF / f"tile/{name}.json").read_text())
    raw = sweep.BUILD / f"tile/{name}/trace.raw"
    if payload_sha256(raw) != dot["samples_sha256"]:
        raise ValueError("source transient changed")
    t, v = read_raw(raw, dot["source"]["stop_ps"])
    pulses = []
    for pair in dot["pins"]["outputs"]:
        for pin, other in [pair, pair[::-1]]:
            trace = dot["edges"][pin]
            for a, b in zip(trace["rise_ps"], trace["fall_ps"], strict=True):
                pulses.append((b - a, pin, other, a))
    w, pin, other, a = min(pulses)
    # Cut both tails before either can touch the neighboring event.
    samples = [
        [round(stamp - a, 5), round(v[pin][i], 7), round(v[other][i], 7)]
        for i, stamp in enumerate(t)
        if -0.35 * w < stamp - a < 1.27 * w
    ]
    return dict(
        source_sha256=dot["samples_sha256"],
        pin=pin,
        rise_ps=a,
        width_ps=round(w, 3),
        sample_count=len(pulses),
        samples=samples,
    )


def pulse(corner, factor, width):
    """Scale both edge durations, changing the width within the upper part only."""
    shape = json.loads(SHAPES.read_text())[corner]
    base = shape["width_ps"]
    samples = shape["samples"]
    stamps = [x for x, _, _ in samples]
    signal = [v / CORNERS[corner].v for _, v, _ in samples]
    (lo, _), (hi, _) = edges(stamps, signal, 0.80)
    if factor * (lo + base - hi) >= width:
        raise ValueError("pulse too short for both edges")
    result = []
    for offset, active, idle in samples:
        frac = min(1, max(0, (offset - lo) / (hi - lo)))
        x = round(factor * offset + (width - factor * base) * frac, 5)
        result.append((x, active, idle))
    return result


def stimuli(corner, factor):
    c = CORNERS[corner]
    widths, gaps = GRID[corner]
    clear = []
    rails = [["Vzero zero 0 PWL(0 0"], ["Vone one 0 PWL(0 0"]]
    cases = []
    pad = c.period
    step = 5 * pad
    slots = [(widths[0], gaps[0])] + [(w, g) for g in gaps[1:] for w in widths]
    for i, (w, g) in enumerate(slots):
        start = i * step
        clear.extend([(start + pad * 0.3, 0), (start + 4.4 * pad, 1)])
        arrivals = [start + pad + k * (w + g) for k in range(len(ss.BITS))]
        shape = pulse(corner, factor, w)
        if shape[-1][0] + 4 >= shape[0][0] + w + g:
            raise ValueError("overlapping pulse tails")
        for bit, a in zip(ss.BITS, arrivals, strict=True):
            on = int(bit)
            for rail in rails:
                rail.append(f"+ {round(a + shape[0][0] - 2, 5)}p 0")
            for offset, active, idle in shape:
                x = round(a + offset, 5)
                rails[on].append(f"+ {x}p {active}")
                rails[1 - on].append(f"+ {x}p {idle}")
            for rail in rails:
                rail.append(f"+ {round(a + shape[-1][0] + 2, 5)}p 0")
        cases.append((w, g, clear[-2][0], clear[-1][0], arrivals))
    pins = "\n".join("\n".join(rail) + ")" for rail in rails)
    return cases, pins + "\n" + source("clear", 1, clear, c.v), len(slots) * step + 1


def measure(cases, t, tr, supply):
    q = [x / supply for x in tr["q"]]
    rows = []
    for width, gap, start, end, arrivals in cases:
        row = dict(width_ps=width, gap_ps=gap)
        lo, hi = bisect_left(t, start), bisect_left(t, end)
        try:
            changes = measure_changes(t[lo:hi], q[lo:hi], ss.BITS, arrivals)
            if any(a >= r for (a, _), r in zip(changes, arrivals[1:])):
                raise ValueError("Q began changing after next input")
            recovery = []
            for rise in arrivals[:-1]:
                first = bisect_left(t, rise + width)
                last = bisect_left(t, rise + width + gap) - 1
                j = last
                while j >= first and min(tr["xrx.setb"][j], tr["xrx.resetb"][j]) >= 0.9 * supply:
                    j -= 1
                if j == last:
                    raise ValueError("latch inputs did not recover")
                recovery.append(t[j + 1] - rise - width)
        except ValueError as exc:
            row["reject"] = str(exc)
        else:
            row["recovery_ps"] = interval(recovery)
            row["min_dwell_ps"] = round(min(b[0] - a[1] for a, b in zip(changes, changes[1:])), 3)
            row["settle_ps"] = interval(b - r for (_, b), r in zip(changes, arrivals))
            row["contamination_ps"] = interval(a - r for (a, _), r in zip(changes, arrivals))
        rows.append(row)
    return rows


def deck(corner, layout, mv, bias, load, factor):
    c = CORNERS[corner]
    params = ss.shifts(layout, mv, bias, 2)
    commands = "".join(f"alter {key} = {value}\nprint {key}\n" for key, value in params.items())
    cases, pins, stop = stimuli(corner, factor)
    lib = "layout" if layout else "io"
    name = f"{lib}_{'skew' if bias else 'uniform'}_{mv}_{load}"
    text = f"""Sense2 {corner} {name}
.option scale=1u klu
.temp {c.temp}
.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0
.include "models.spice"
.include "and.spice"
.include "{lib}.spice"
Vdd vdd 0 {c.v}
{pins}
Xrx one zero clear q vdd surf_rx_sense2
Cq q 0 {load}f
.save v(q) v(xrx.setb) v(xrx.resetb)
.control
set num_threads=1
{commands}tran {c.step}p {stop}p 0 {c.step}p
write trace.raw all
quit
.endc
.end
"""
    return text, name, cases, params, stop


def run(corner, layout, mv, bias, load, factor):
    dest = OUT / corner
    text, name, cases, params, stop = deck(corner, layout, mv, bias, load, factor)
    source_file, log, results = [dest / f"{name}.{ext}" for ext in ("sp", "log", "json")]
    raw = dest / "trace.raw"
    raw.unlink(missing_ok=True)
    source_file.write_text(text)
    subprocess.run(
        ["ngspice", "-n", "-b", source_file.name, "-o", log.name],
        cwd=dest,
        check=True,
        stdout=subprocess.DEVNULL,
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
    )
    diagnostics = log.read_text().lower()
    applied = {k: float(v) for k, v in re.findall(r"(@\S+\[delvto\])\s*=\s*(\S+)", diagnostics)}
    if any(x in diagnostics for x in ("error", "warning", "aborted")) or applied != params:
        raise RuntimeError(f"check {log}")
    t, tr = read_raw(raw, stop)
    rows = measure(cases, t, tr, CORNERS[corner].v)
    passing = [r for r in rows[1:] if "reject" not in r]
    print(
        corner,
        name,
        [r["width_ps"] for r in rows[1:] if "reject" in r],
        max((r["settle_ps"][1] for r in passing), default=None),
        min((r["contamination_ps"][0] for r in passing), default=None),
        max((r["recovery_ps"][1] for r in passing), default=None),
        flush=True,
    )
    result = dict(
        corner=corner,
        layout=layout,
        mv=mv,
        bias=bias,
        load_ff=load,
        slew_scale=factor,
        step_ps=CORNERS[corner].step,
        deck_sha256=sha256(text.encode()).hexdigest(),
        rows=rows,
    )
    results.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def prepare():
    sweep.fetch_models()
    for corner in GRID:
        dest = OUT / corner
        stage(dest, corner)
        (dest / "layout.spice").write_text(shared((ss.SURF / "layout/sense2.spice").read_text()))
        (dest / "io.spice").write_text(
            (ss.HERE / "io.spice").read_text() + (ss.HERE / "sense2.spice").read_text()
        )


def trials():
    for load, factor in LOADS:
        for corner in GRID:
            for layout in (True, False):
                for mv, bias in SHIFTS:
                    yield corner, layout, mv, bias, load, factor


def limits(width, gap, settle, contamination):
    return dict(
        min_width_ps=width, min_gap_ps=gap, max_settle_ps=settle, min_contamination_ps=contamination
    )


RULES = {
    "tt": limits(110, 300, 250, 80),
    "ff": limits(70, 200, 170, 50),
    "ss": limits(350, 1200, 900, 250),
}


def envelope(rows, corner, load):
    selected = [
        r
        for trial in rows
        if trial["corner"] == corner and trial["load_ff"] == load
        for r in trial["rows"][1:]
    ]
    if len(selected) != len(GRID[corner][0]) * 2 * 2 * len(SHIFTS):
        raise ValueError("incomplete receiver grid")
    accepted = [r for r in selected if "reject" not in r]
    stats = dict(
        points=len(selected),
        rejected=len(selected) - len(accepted),
        max_settle_ps=max(r["settle_ps"][1] for r in accepted),
        min_contamination_ps=min(r["contamination_ps"][0] for r in accepted),
        max_recovery_ps=max(r["recovery_ps"][1] for r in accepted),
        min_dwell_ps=min(r["min_dwell_ps"] for r in accepted),
    )
    guard = RULES[corner]
    stats["within_limits"] = (
        stats["rejected"] == 0
        and stats["max_settle_ps"] <= guard["max_settle_ps"]
        and stats["min_contamination_ps"] >= guard["min_contamination_ps"]
        and stats["max_recovery_ps"] < guard["min_gap_ps"]
        and stats["min_dwell_ps"] > 0
        and min(r["width_ps"] for r in accepted) == guard["min_width_ps"]
        and min(r["gap_ps"] for r in accepted) == guard["min_gap_ps"]
    )
    return stats


def hashes():
    paths = ["io/sense2.py", "io/terminal.json", "io/aperture.json", "sweep.py"]
    return ss.hashes() | {p: sha256((ss.SURF / p).read_bytes()).hexdigest() for p in paths}


def report(rows):
    summary = {
        corner: {str(load): envelope(rows, corner, load) for load, _ in LOADS} for corner in GRID
    }
    if not all(summary[c]["6"]["within_limits"] for c in GRID):
        raise ValueError(f"measured pulse outside limits {summary}")
    version = subprocess.check_output(["ngspice", "-v"], text=True)
    result = dict(
        source_sha256=hashes(),
        revision=sweep.REV,
        ngspice=next(s.split()[1] for s in version.splitlines() if "ngspice-" in s),
        bits=ss.BITS,
        envelope=RULES,
        measured=summary,
        trials=rows,
    )
    dest = OUT / "results.json"
    dest.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(summary)
    print(dest)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--extract", action="store_true", help="check samples against dot4 transients"
    )
    args = parser.parse_args()
    if args.extract and {c: extract(c) for c in GRID} != json.loads(SHAPES.read_text()):
        raise ValueError("terminal pulse mismatch")
    prepare()
    report([run(*case) for case in trials()])


if __name__ == "__main__":
    main()
