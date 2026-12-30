"""Sweep SS receiver capture with a pulse shape measured at a loaded dot output."""

from bisect import bisect_left
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.io.boundary import BUILD, HERE, SURF, measure_changes, source, interval
from surfing.layout.deck import shared
from surfing.tile.shared import stage
from surfing.tile.trace import payload_sha256, read_raw
from surfing import sweep

OUT = BUILD / "aperture"
VDD = 1.4
BITS = "1010"
SLOT = 12500
WIDTHS = [240, 280, 300, 320, 340, 350, 360, 370, 380, 400, 425, 464]
GAPS = [300, 1800]
SHAPE = HERE / "ss_pulse.json"


def extract():
    """Keep the shortest half-supply event in the SS dot-product transient."""
    dot = json.loads((SURF / "tile/dot4_ss.json").read_text())
    raw = sweep.BUILD / "tile/dot4_ss/trace.raw"
    if payload_sha256(raw) != dot["samples_sha256"]:
        raise ValueError("source transient changed")
    t, v = read_raw(raw, dot["source"]["stop_ps"])
    pulses = []
    for pair in dot["pins"]["outputs"]:
        for name, other in [pair, pair[::-1]]:
            trace = dot["edges"][name]
            for a, b in zip(trace["rise_ps"], trace["fall_ps"], strict=True):
                pulses.append((b - a, name, other, a))
    w, name, other, a = min(pulses)
    samples = [
        [round(stamp - a, 5), round(v[name][i], 7), round(v[other][i], 7)]
        for i, stamp in enumerate(t)
        if -165 < stamp - a < w + 95
    ]
    return dict(
        source_sha256=dot["samples_sha256"],
        pin=name,
        rise_ps=a,
        width_ps=round(w, 3),
        sample_count=len(pulses),
        samples=samples,
    )


def stimuli(sense=0, medium=False):
    shape = json.loads(SHAPE.read_text())
    base = shape["width_ps"]
    clear = []
    rails = [["Vzero zero 0 PWL(0 0"], ["Vone one 0 PWL(0 0"]]
    cases = []
    widths = WIDTHS if sense != 2 else [300, 320, 340, 350, 370, 425, 464, 560, 650]
    for g in [1200] if medium else GAPS:
        for w in widths[3:] if medium else widths:
            start = len(cases) * SLOT
            clear.extend([(start + 900, 0), (start + 11000, 1)])
            arrivals = [start + 2000 + i * (w + g) for i in range(len(BITS))]
            for bit, a in zip(BITS, arrivals, strict=True):
                on = int(bit)
                for rail in rails:
                    rail.append(f"+ {a - 170}p 0")
                for offset, active, inactive in shape["samples"]:
                    # Stretch only the top of the pulse. Keep the measured
                    # edges, overshoot and inactive rail together.
                    pos = min(1, max(0, (offset - 130) / (base - 220)))
                    x = round(a + offset + (w - base) * pos, 5)
                    rails[on].append(f"+ {x}p {active}")
                    rails[1 - on].append(f"+ {x}p {inactive}")
                for rail in rails:
                    rail.append(f"+ {a + w + 115}p 0")
            cases.append((w, g, start, arrivals))
    pins = "\n".join("\n".join(rail) + ")" for rail in rails)
    return cases, pins + "\n" + source("clear", 1, clear, VDD)


def shifts(layout, mv, bias, sense):
    """Increase |Vt| together, or skew the two feedback paths in opposite directions."""
    if not mv:
        return {}
    # Positive bias reinforces the initial low state of Q. Apply the same
    # shift to extracted devices by matching the gate nets.
    devices = (
        "xq.xp",
        "xn3",
        "xc.xp",
        "xs.xp2",
        "xp3",
        "xs.xn1",
        "xs.xp1",
        "xf.xp",
        "xp2",
        "xn2",
        "xn1",
        "xt.xn",
        "xq.xn",
        "xf.xn",
        "xc.xn",
        "xs.xn2",
        "xp1",
        "xt.xp",
    )
    # Positive DELVTO weakens an n-device and strengthens a p-device.
    signs = (-1, 1, 1, -1, 1, -1, -1, -1, 1, 1, 1, 1, -1, -1, 1, -1, 1, 1)
    out = {}
    if layout:
        cell = ("surf_rx", "surf_rx_sense", "surf_rx_sense2")[sense]
        path = ("layout/support.spice", "layout/sense.spice", "layout/sense2.spice")[sense]
        text = (SURF / path).read_text().split(".subckt " + cell + " ")[1].split(".ends")[0]
        for line in text.splitlines():
            if not line.startswith("X"):
                continue
            inst, _, gate, _, _, model, *_ = line.split()
            sign = -1 if "pfet" in model else 1
            if bias:
                sign = -1 if gate in ("qb", "setb", "zero") else 1
            out[f"@m.xrx.m{inst[1:]}[delvto]"] = sign * mv / 1000
        if len(out) != 18:
            raise ValueError("unexpected receiver layout")
        return out
    for i, d in enumerate(devices):
        inst = d + ".mfet"
        sign = signs[i] if bias else (-1 if d.split(".")[-1].startswith("xp") else 1)
        out[f"@m.xrx.{inst}[delvto]"] = sign * mv / 1000
    return out


def run(layout, mv=0, bias=False, step=6.07, sense=0, *, remeasure=False, medium=False):
    cases, pins = stimuli(sense, medium)
    name = f"{'layout' if layout else 'schematic'}_{'skew' if bias else 'uniform'}_{mv}_{step}"
    cell = ("surf_rx", "surf_rx_sense", "surf_rx_sense2")[sense]
    lib = "layout" if layout else "io"
    if sense:
        label = "sense2" if sense == 2 else "sense"
        name = label + "_" + name
        lib += "_" + label
    if medium:
        name += "_1200"
    print(name, flush=True)
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    params = shifts(layout, mv, bias, sense)
    commands = "".join(f"alter {key} = {value}\nprint {key}\n" for key, value in params.items())
    stop = len(cases) * SLOT + 1
    text = f"""SS pulse aperture {name}
.option scale=1u klu
.temp -40
.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0
.include "../models.spice"
.include "../and.spice"
.include "../{lib}.spice"
Vdd vdd 0 1.4
{pins}
Xrx one zero clear q vdd {cell}
Cq q 0 6f
.save v(q)
.control
set num_threads=1
{commands}tran {step}p {stop}p 0 {step}p
write trace.raw all
quit
.endc
.end
"""
    if sense == 2:
        text = text.replace(".save v(q)", ".save v(q) v(xrx.setb) v(xrx.resetb)")
    deck = dest / "run.sp"
    log = dest / "run.log"
    raw = dest / "trace.raw"
    if remeasure:
        if deck.read_text() != text:
            raise ValueError(f"stale deck {deck}")
    else:
        deck.write_text(text)
        raw.unlink(missing_ok=True)
        subprocess.run(
            ["ngspice", "-n", "-b", "run.sp", "-o", "run.log"],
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
    q = [x / VDD for x in tr["q"]]
    rows = []
    for w, g, start, arrivals in cases:
        lo = bisect_left(t, start + 900)
        hi = bisect_left(t, start + 11000)
        row = dict(width_ps=w, gap_ps=g)
        try:
            changes = measure_changes(t[lo:hi], q[lo:hi], BITS, arrivals)
            if any(a >= r for (a, _), r in zip(changes, arrivals[1:])):
                raise ValueError("Q began changing after the next input")
            if sense == 2:
                recovery = []
                for a in arrivals[:-1]:
                    start_idx = bisect_left(t, a + w)
                    end_idx = bisect_left(t, a + w + g)
                    j = end_idx - 1
                    while (
                        j >= start_idx and min(tr["xrx.setb"][j], tr["xrx.resetb"][j]) >= 0.9 * VDD
                    ):
                        j -= 1
                    if j == end_idx - 1:
                        raise ValueError("latch inputs did not recover")
                    recovery.append(t[j + 1] - a - w)
                row["recovery_ps"] = interval(recovery)
        except ValueError as exc:
            row["reject"] = str(exc)
        else:
            row["min_dwell_ps"] = round(min(b[0] - a[1] for a, b in zip(changes, changes[1:])), 3)
            row["settle_ps"] = interval(b - r for (_, b), r in zip(changes, arrivals))
            row["contamination_ps"] = interval(a - r for (a, _), r in zip(changes, arrivals))
        rows.append(row)
    result = dict(
        cell=cell,
        layout=layout,
        mv=mv,
        bias=bias,
        step_ps=step,
        deck_sha256=sha256(text.encode()).hexdigest(),
        rows=rows,
    )
    (dest / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def prepare():
    sweep.fetch_models()
    stage(OUT, "ss")
    (OUT / "layout.spice").write_text(shared((SURF / "layout/support.spice").read_text()))
    (OUT / "io.spice").write_bytes((HERE / "io.spice").read_bytes())
    for cell in ("sense", "sense2"):
        schematic = (HERE / "io.spice").read_text() + (HERE / f"{cell}.spice").read_text()
        (OUT / f"io_{cell}.spice").write_text(schematic)
        (OUT / f"layout_{cell}.spice").write_text(
            shared((SURF / f"layout/{cell}.spice").read_text())
        )


def cases():
    for cell in range(3):
        for layout in (False, True):
            for mv, bias in ((0, False), (-25, False), (25, False), (-25, True), (25, True)):
                yield layout, mv, bias, cell, False
                if cell == 2:
                    yield layout, mv, bias, cell, True
    for mv in (-50, 50):
        yield False, mv, True, 0, False


def envelope(trials):
    """Check the new, SS-only limits against all qualifying grid points."""
    guard = dict(min_width_ps=350, min_gap_ps=1200, max_settle_ps=900, min_contamination_ps=250)
    accepted = []
    for trial in trials:
        if trial["cell"] != "surf_rx_sense2":
            continue
        for row in trial["rows"]:
            if row["width_ps"] < guard["min_width_ps"] or row["gap_ps"] < guard["min_gap_ps"]:
                continue
            if (
                "reject" in row
                or row["min_dwell_ps"] <= 0
                or row["settle_ps"][1] > guard["max_settle_ps"]
                or row["contamination_ps"][0] < guard["min_contamination_ps"]
                or row["recovery_ps"][1] >= guard["min_gap_ps"]
            ):
                raise ValueError(f"receiver check failed for {row}")
            accepted.append(row)
    if len(accepted) != 120:
        raise ValueError("incomplete receiver aperture grid")
    return guard, dict(
        points=len(accepted),
        max_settle_ps=max(r["settle_ps"][1] for r in accepted),
        min_contamination_ps=min(r["contamination_ps"][0] for r in accepted),
        max_recovery_ps=max(r["recovery_ps"][1] for r in accepted),
        min_dwell_ps=min(r["min_dwell_ps"] for r in accepted),
    )


def hashes():
    paths = (
        "and.spice",
        "io/aperture.py",
        "io/ss_pulse.json",
        "io/boundary.py",
        "io/io.spice",
        "io/sense.spice",
        "io/sense2.spice",
        "models.sha256",
        "layout/deck.py",
        "layout/support.spice",
        "layout/sense.spice",
        "layout/sense2.spice",
        "tile/shared.py",
        "tile/trace.py",
    )
    return {p: sha256((SURF / p).read_bytes()).hexdigest() for p in paths}


def main():
    from argparse import ArgumentParser

    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--extract", action="store_true", help="check source samples against the SS dot run"
    )
    parser.add_argument(
        "--remeasure", action="store_true", help="reread matching completed transients"
    )
    args = parser.parse_args()
    if args.extract and extract() != json.loads(SHAPE.read_text()):
        raise ValueError("pulse sample mismatch")
    prepare()
    start = hashes()
    trials = [
        run(layout, mv, bias, sense=cell, medium=medium, remeasure=args.remeasure)
        for layout, mv, bias, cell, medium in cases()
    ]
    if start != hashes():
        raise ValueError("receiver sources changed during run")
    guard, bounds = envelope(trials)
    version = subprocess.check_output(["ngspice", "-v"], text=True)
    data = dict(
        source_sha256=start,
        revision=sweep.REV,
        ngspice=next(s.split()[1] for s in version.splitlines() if "ngspice-" in s),
        supply_v=VDD,
        temperature_c=-40,
        bits=BITS,
        envelope={"ss": guard},
        measured=bounds,
        trials=trials,
    )
    dest = OUT / "results.json"
    dest.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(bounds)
    print(dest)


if __name__ == "__main__":
    main()
