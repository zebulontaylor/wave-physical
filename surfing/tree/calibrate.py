"""Compare passive timing-pin capacitances against a switching bank at TT."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing import sweep
from surfing.layout.deck import remap, shared
from surfing.tile.shared import stage
from surfing.tile.trace import edges, read_raw, widths
from surfing.tree import measure
from surfing.tree.pins import metal_loads

GATES = ("surf_tx", "sbuf", "sxor")
CASES = {"schematic": ("active", "fixed", "extra1", "extra2"),
         "layout": ("active", "fixed", "metal", "metal1")}


def trial(geometry, case):
    """Preserve the three taps, all padding and the nominal π sections."""
    source, meta, _ = measure.deck("tt", "nominal")
    root = measure.SURF
    if geometry == "layout":
        files = {p: shared((root/"layout"/p).read_text()) for p in ("raised.spice", "support.spice")}
        source = remap(source.replace('.include "dual.spice"\n.include "io.spice"\n.include "chain.spice"',
                                      '.include "raised.spice"\n.include "support.spice"'))
    else:
        files = {Path(p).name: (root/p).read_text() for p in measure.CELLS}
    loads = {}
    if case != "active":
        incident = metal_loads()["incident_ff"] if case.startswith("metal") else {}
        extra = int(case[-1]) if case[-1].isdigit() else 0
        loads = {kind: round(base+incident.get(kind, 0)+extra, 6)
                 for kind, base in zip(GATES, (6, 3, 3), strict=True)}
        lines = []
        for line in source.splitlines():
            if re.match(r"(?:Vd\d+|C[tn]\d+o\d+) ", line):
                continue
            if line.startswith(".save "):
                signals = [p for p in line.split()[1:] if not re.match(r"v\([tn]\d+o\d+\)", p)]
                if not signals:
                    continue
                line = ".save "+" ".join(signals)
            if line.startswith("X") and line.split()[-1] in loads:
                pin, = re.findall(r"\bu\d+p\d+\b", line)
                line = f"Cproxy{pin} {pin} 0 {loads[line.split()[-1]]}f"
            lines.append(line)
        if sum(line.startswith("Cproxy") for line in lines) != sum(measure.WIDTHS):
            raise ValueError("incomplete passive bank")
        source = "\n".join(lines)+"\n"
    return source, files, meta, loads


def run(geometry, case, reuse):
    source, includes, meta, loads = trial(geometry, case)
    dest = measure.BUILD/("pins_"+geometry+"_"+case)
    if not reuse:
        stage(dest, "tt")
        (dest/"run.sp").write_text(source)
        for filename, body in includes.items():
            (dest/filename).write_text(body)
        (dest/"trace.raw").unlink(missing_ok=True)
        subprocess.run(["ngspice", "-n", "-b", "run.sp", "-o", "run.log"], cwd=dest, check=True,
                       stdout=subprocess.DEVNULL,
                       env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"})
    for name, content in {"run.sp": source, **includes}.items():
        if (dest/name).read_text() != content:
            raise ValueError(f"changed {name} in {dest}")
    log = (dest/"run.log").read_text().lower()
    if any(s in log for s in ("aborted", "error", "warning")):
        raise ValueError(f"check {dest}/run.log")
    time, volts = read_raw(dest/"trace.raw", meta["stop_ps"])
    if edges(time, volts["clk"], .9)["rise_ps"] != meta["roots_ps"]:
        raise ValueError("clock schedule mismatch")
    rows, incoming = {}, []
    for k, kind in enumerate(GATES):
        if not loads:
            # Verify the active bank emits the intended rail sequence.
            _, incoming = measure.bank_stats(k, time, volts, meta, incoming)
        delays, lengths, slew, peaks = [], [], [], []
        tap = measure.pulses(time, volts[f"f{k}"], 1.8, 3, "tap")[0]
        for p in range(measure.WIDTHS[k]):
            pin = f"u{k}p{p}"
            trace, rise, _ = measure.pulses(time, volts[pin], 1.8, 3, pin)
            delays.extend(x-y for x, y in zip(trace["rise_ps"], tap["rise_ps"], strict=True))
            lengths.extend(widths(trace))
            slew.extend(rise)
            peaks.extend(trace["peak_v"])
        rows[kind] = dict(pulses=len(delays), insertion_ps=round(median(delays), 3),
                          width_ps=round(median(lengths), 3), rise_ps=round(median(slew), 3),
                          min_peak_v=min(peaks))
    files = ["run.sp", "and.spice", "models.spice", *includes]
    hashes = {name: sha256((dest/name).read_bytes()).hexdigest() for name in files}
    return dict(sha256=hashes, loads_ff=loads, banks=rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--read", action="store_true", help="measure matching saved transients")
    args = parser.parse_args()
    sweep.fetch_models()
    results = {}
    for geometry, options in CASES.items():
        results[geometry] = {}
        for case in options:
            row = run(geometry, case, args.read)
            results[geometry][case] = row
            print(geometry, case, [v["insertion_ps"] for v in row["banks"].values()], flush=True)
    (measure.BUILD/"calibration.json").write_text(json.dumps(results, indent=2)+"\n")
