"""Compare an alternate arithmetic library on a compiled pre-route TT burst."""

import argparse
import json
from pathlib import Path

from surfing.compact_route.route import DATA, check_library
from surfing.compile.check import measure
from surfing.compile.emit import design, layout, vectors
from surfing.extracted.run import simulate, stage
from surfing.layout.deck import shared


def alternate(graph, rows, lef, **options):
    """Keep the graph, interface, timing chain and wire recipe fixed."""
    d = layout(design(graph, rows, **options))
    source = check_library(lef, DATA).with_suffix(".spice")
    logic = shared(source.read_text())

    def ports(text):
        return sorted(line.split() for line in text.splitlines() if line.startswith(".subckt"))

    files = d["cell_files"]
    if source.name in files or source.name in ("models.spice", "and.spice"):
        raise ValueError("expected a separate arithmetic library")
    if ports(files.pop("folded.spice")) != ports(logic):
        raise ValueError("different arithmetic cell pins")
    files[source.name] = logic
    d["deck"] = d["deck"].replace('.include "folded.spice"', f'.include "{source.name}"')
    d["profile"] = source.stem
    return d


def run(graph, rows, dest, lef=None, read=None, *, high_ps=None):
    d = (layout(design(graph, rows, high_ps=high_ps)) if lef is None
         else alternate(graph, rows, lef, high_ps=high_ps))
    stage(d, dest)
    simulate(dest)
    r = measure(d, dest, read)
    (dest/"results.json").write_text(json.dumps(r, indent=2, allow_nan=False)+"\n")
    return r


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("vectors", type=Path)
    parser.add_argument("lef", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--read", type=float, help="fixed observation delay in ps")
    parser.add_argument("--high-ps", type=int, help="root high width in ps")
    args = parser.parse_args()
    report = run(json.loads(args.graph.read_text()), vectors(args.vectors),
                 args.out, args.lef, args.read, high_ps=args.high_ps)
    print(report["verdict"], report["errors"], report["read_ps"], "ps", report["energy_pj"], "pJ")
    raise SystemExit(int(report["verdict"] != "pass"))
