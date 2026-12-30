"""Collect the load sweep and price each sizing plan using drawn cell widths."""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))

from surfing.drive.resize import assignments, PIN_FF
from surfing.drive.sweep_load import BUILD, CASES, CORNERS, LOADS, PERIOD, PHASES, VARIANTS
from surfing.layout.cells import HEIGHT, surfing

FIELDS = ("op", "bits", "load_ff", "phase_ps", "delay_ps", "width_ps", "peak_fraction",
          "wrong_peak_fraction", "recovery_ps", "valid")
SOURCES = ("and.spice", "models.sha256", "cells/dual.spice", "cells/characterize.py",
           "layout/rails.spice", "layout/deck.py", "tile/shared.py", "tile/trace.py",
           "drive/sweep_load.py", "drive/resize.py", "drive/strong.spice", "drive/sized.spice",
           "drive/layout.json")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def plan(route):
    hashes = json.loads((route / "results.json").read_text())["sha256"]
    inputs = {name: digest(route / name) for name in ("graph.json", "rc.json", "routed.spef")}
    if any(hashes[name] != value for name, value in inputs.items()):
        raise ValueError(f"route files changed in {route}")
    data = assignments(*(json.loads((route / name).read_text()) for name in ("graph.json", "rc.json")))
    sizes = json.loads((HERE / "layout.json").read_text())["cells"]
    counts = Counter((op, tier) for op, tier, _ in data.values())
    before, after, changes = 0, 0, 0
    for (op, tier), count in counts.items():
        area = HEIGHT*surfing(op).width/1e6
        before += area*count
        if tier != 1:
            changes += count
            area = sizes[f"{op}_x{tier}"]["area_um2"]
        after += area*count
    return dict(sha256=inputs, sink_estimate_ff=PIN_FF, gates=len(data), changed=changes,
                counts={f"{op}_x{tier}": n for (op, tier), n in sorted(counts.items())},
                max_estimated_load_ff=max(x[2] for x in data.values()),
                above_tested_load=sum(x[2] > max(LOADS) for x in data.values()),
                original_logic_um2=round(before, 6), resized_logic_um2=round(after, 6),
                added_logic_um2=round(after-before, 6))


def compress(corner, variant):
    path = BUILD / corner / variant
    rows = json.loads(path.with_suffix(".json").read_text())
    loads = LOADS[2:] if variant.endswith("sized") else LOADS
    expected = [(op, bits, load, None if p is None else round(p*CORNERS[corner].width/180))
                for p in PHASES[1:] for op, bits in CASES.items() for load in loads]
    if [tuple(row[k] for k in FIELDS[:4]) for row in rows] != expected:
        raise ValueError(f"wrong sweep grid for {path}")
    version = re.search(r"(ngspice-[\d.]+) done", path.with_suffix(".log").read_text())
    return dict(ngspice=version.group(1), deck_sha256=digest(path.with_suffix(".sp")),
                passing=sum(r["valid"] for r in rows),
                samples=[[r[k] for k in FIELDS] for r in rows])


def report(routes):
    corners = {}
    for key, c in CORNERS.items():
        corners[key] = dict(supply_v=c.volts, temperature_c=c.temp, data_width_ps=c.width,
                            assist_width_ps=c.fast, slew_ps=c.slew, max_step_ps=c.step,
                            period_ps=PERIOD[key], **{v: compress(key, v) for v in VARIANTS})
    return dict(sha256={name: digest(SURF / name) for name in SOURCES},
                fields=FIELDS, corners=corners, routes={p.name: plan(p) for p in routes})


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("routes", type=Path, nargs="+")
    args = p.parse_args()
    result = json.dumps(report(args.routes), indent=2, allow_nan=False)
    # Keep one numeric pulse sample per line in the checked-in table.
    result = re.sub(r"\[\n +(\"s\w+\",[^\[\]]+)\]", lambda m: "["+" ".join(m[1].split())+"]", result)
    (BUILD / "results.json").write_text(result+"\n")
