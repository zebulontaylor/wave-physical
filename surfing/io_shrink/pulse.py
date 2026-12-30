"""Compare two extracted control libraries on the same launch and capture fixture."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing.io.boundary import (
    BITS,
    CORNERS,
    dual_times,
    interval,
    measure_changes,
    pulse_times,
    samples,
    source,
)
from surfing.layout.deck import shared
from surfing.tile.shared import CACHE, stage

NODES = "tap trunk launch at af bt bf aq bq step5".split()
PERIOD = {"tt": 640, "ff": 420, "ss": 2000}
LIBS = {"narrow": SURF / "autocell/narrow.spice", "controls": HERE / "controls.spice"}


def fixture(corner):
    p = PERIOD[corner]
    c = CORNERS[corner]
    roots = [(2 + i) * p for i in range(len(BITS))]
    clock = [(r + offset, bit) for r in roots for offset, bit in [(0, 1), (p * 0.35, 0)]]
    data = [(r - p * 0.2, int(bit)) for r, bit in zip(roots, BITS)]
    deck = [
        "SKY130 control-cell fixture",
        ".option scale=1u klu",
        f".temp {c.temp}",
        ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
        '.include "models.spice"',
        '.include "cells.spice"',
        f"Vdd vdd 0 {c.v}",
        source("clk", 0, clock, c.v, c.slew / 2),
        source("d", 0, data, c.v, c.slew / 2),
        source("clear", 1, [(p, 0)], c.v, c.slew / 2),
        "Xtap clk vdd tap vdd surf_tap_240",
        "Xtrunk tap trunk vdd inv_230",
        "Xlaunch trunk launch vdd inv_240",
        "Xtx d launch at af bt bf vdd surf_tx2",
        "Xra at af clear aq vdd surf_rx",
        "Xrb bt bf clear bq vdd surf_rx",
    ]
    for node in NODES[:-1]:
        deck.append(f"C{node} {node} 0 6f")
    # Probe the smaller timing inverters on a separate branch of the ideal clock.
    prev = "clk"
    for i, size in enumerate((55, 70, 80, 95, 115, 115)):
        deck.append(f"Xi{i} {prev} step{i} vdd inv_{size:03d}")
        deck.append(f"Cs{i} step{i} 0 1f")
        prev = f"step{i}"
    vectors = " ".join(f"v({k})" for k in NODES)
    deck += [
        ".control",
        "set num_threads=1",
        "set wr_singlescale",
        "set numdgt=10",
        f"tran 1p {roots[-1] + 2 * p}p 0 1p",
        "wrdata trace.dat " + vectors,
        "quit",
        ".endc",
        ".end",
        "",
    ]
    return "\n".join(deck), roots


def measure(t, signals, roots, period):
    launch = pulse_times(t, signals["launch"], len(BITS), "launch")
    tap = pulse_times(t, signals["tap"], len(BITS), "tap")
    small = pulse_times(t, signals["step5"], len(BITS), "step5")
    results = {
        "tap_delay_ps": interval(a - r for (a, b), r in zip(tap, roots)),
        "small_chain_delay_ps": interval(a - r for (a, b), r in zip(small, roots)),
        "launch_delay_ps": interval(a - r for (a, b), r in zip(launch, roots)),
        "launch_width_ps": interval(b - a for a, b in launch),
    }
    if any(b >= r + 0.8 * period for (a, b), r in zip(launch, roots)):
        raise ValueError("Launch extends into the data change interval")
    for prefix in ("a", "b"):
        rails = dual_times(t, signals, prefix, BITS)
        q = signals[prefix + "q"]
        changes = measure_changes(t, q, BITS, [a for a, b in rails])
        toggles = [r for r, bit, prev in zip(roots, BITS, "0" + BITS) if bit != prev]
        sampled = samples(t, q, [(r + 0.95 * period, 0) for r in roots])
        if sampled != BITS or any(not lo < a < hi for (lo, hi), (a, _) in zip(launch, rails)):
            raise ValueError(f"Wrong word or launch on {prefix}: {sampled}")
        results[prefix] = {
            "bits": sampled,
            "tx_delay_ps": interval(a - lo for (lo, _), (a, _) in zip(launch, rails)),
            "tx_width_ps": interval(b - a for a, b in rails),
            "root_to_settled_q_ps": interval(b - r for (a, b), r in zip(changes, toggles, strict=True)),
        }
    return results


def simulate(dest, name, corner):
    stage(dest, corner)
    text, roots = fixture(corner)
    (dest / "cells.spice").write_text(shared(LIBS[name].read_text()))
    (dest / "run.sp").write_text(text)
    log = dest / "run.log"
    trace = dest / "trace.dat"
    trace.unlink(missing_ok=True)
    subprocess.run(
        ["ngspice", "-n", "-b", "run.sp", "-o", log.name],
        cwd=dest,
        check=True,
        stdout=subprocess.DEVNULL,
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
    )
    if any(term in log.read_text().lower() for term in ("error", "warning", "aborted")):
        raise RuntimeError(f"Check {log}")
    rows = [list(map(float, line.split())) for line in trace.read_text().splitlines()]
    t, *vectors = zip(*rows, strict=True)
    signals = {k: [v / CORNERS[corner].v for v in vec] for k, vec in zip(NODES, vectors, strict=True)}
    return measure([v * 1e12 for v in t], signals, roots, PERIOD[corner])


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def run(out):
    report = out / "pulse.json"
    report.unlink(missing_ok=True)
    models = SURF / "models.sha256"
    for line in models.read_text().splitlines():
        expected, path = line.split()
        if digest(CACHE / Path(path).name) != expected:
            raise ValueError(f"Model hash mismatch for {path}")
    data = {
        "bits": BITS,
        "period_ps": PERIOD,
        "models_sha256": digest(models),
        "spice_sha256": {name: digest(path) for name, path in LIBS.items()},
    }
    for corner in PERIOD:
        data[corner] = {}
        for name in LIBS:
            row = simulate(out / corner / name, name, corner)
            data[corner][name] = row
            print(corner, name, row["launch_delay_ps"], row["a"]["root_to_settled_q_ps"], flush=True)
    report.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=SURF.parent / "build/surfing/io_shrink")
    run(parser.parse_args().out)
