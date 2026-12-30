"""Measure average per-launch supply draws by cell family in a compiled TT burst."""

import argparse
from hashlib import sha256
import json
from math import isclose
import os
from pathlib import Path
import subprocess

from surfing.compile.check import measure
from surfing.compile.emit import design, layout, vectors
from surfing.extracted.run import stage
from surfing.power_opt.parts import project
from surfing.power_opt.sense import instrument, split
from surfing.tile.trace import payload_sha256, read_raw


def probe(graph, words, dest, *, reuse=False, weak=False):
    d = layout(design(graph, words, weak=weak))
    library = d["profile"] + ".spice"
    logic, rails = split(d["cell_files"][library])
    deck, counts, sensors = instrument(d["deck"], rails)
    d.update(deck=deck)
    d["cell_files"][library] = logic
    if not reuse:
        stage(d, dest)
        with (dest/"run.log").open("w") as log:
            subprocess.run(["ngspice", "-n", "-b", "-r", "parts.raw", "run.sp"], cwd=dest,
                           env={**os.environ, "OMP_NUM_THREADS": "1", "OMP_THREAD_LIMIT": "1",
                                "OPENBLAS_NUM_THREADS": "1"}, check=True,
                           stdout=log, stderr=subprocess.STDOUT)
    currents = project(dest)
    r = measure(d, dest)
    if sorted(currents) != sensors or r["verdict"] != "pass":
        raise ValueError(f"incomplete probes or failed burst in {dest}")
    t, volts = read_raw(dest/"trace.raw", r["source"]["stop_ps"])
    if max(abs(i + sum(values[j] for values in currents.values()))
           for j, i in enumerate(volts["i(vdd)"])) > 1e-8:
        raise ValueError("probes do not account for all supply current")

    def energy(values):
        # A × ps × V = pJ. Keep the sign of current through each zero-volt sensor.
        return 1000 * r["supply_v"] * sum((b-a)*(x+y)/2 for a, b, x, y in
                                        zip(t, t[1:], values, values[1:])) / len(words)

    parts = {key: round(energy(values), 6) for key, values in currents.items()}
    if not isclose(sum(parts.values()) * len(words) / 1000, r["energy_pj"], abs_tol=1e-6):
        raise ValueError("integrated probe energy differs from total supply energy")
    return dict(counts=counts, sensor_fj=parts, launches=len(words), energy_pj=r["energy_pj"],
                graph_sha256=r["graph_sha256"], deck_sha256=sha256(deck.encode()).hexdigest(),
                probes_sha256=payload_sha256(dest/"parts.raw"), includes_sha256=r["includes_sha256"],
                ngspice=r["ngspice"], min_margin_ps=min(r["q"]["margin_ps"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("vectors", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--weak", action="store_true", help="measure the Weak arithmetic cells")
    parser.add_argument("--reuse", action="store_true", help="reanalyze a previous probe run")
    a = parser.parse_args()
    row = probe(json.loads(a.graph.read_text()), vectors(a.vectors), a.out, reuse=a.reuse, weak=a.weak)
    print(json.dumps(row, indent=2, sort_keys=True))
