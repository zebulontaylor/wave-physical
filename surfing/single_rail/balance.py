"""Use wave-eda's branch delay optimizer on each static cone between FAST relays."""

import argparse
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
import json
from math import ceil, floor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from . import map as mapper

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "wave-eda"))
from balance.__main__ import delay
from balance.graph import Arc, EDGES, Graph, optimize
from balance.mixed import delay_area
from balance.physical import CORNERS, check_arcs

# The smaller step can fit a tighter window than the longer delay cell.
FRACTIONS = {"clkdlybuf4s25_1": .65, "dlygate4sd3_1": .8}


def extract(data, inputs, outputs, liberty, stage, load_ff):
    """Annotate the static stage with pin capacitance and ideal source ramps."""
    env = dict(os.environ, SR_LIB=str(liberty.resolve()), SR_SLEW="0.06" if stage else "0.018",
               SR_LOAD=str(load_ff / 1000))
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "stage.v").write_text(mapper.verilog("stage", inputs, outputs, data))
        run = subprocess.run(["sta", "-no_init", "-exit", str(Path(__file__).with_suffix(".tcl"))],
                             cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True)
    if run.returncode or "Error:" in run.stdout or "Warning:" in run.stdout:
        raise ValueError(run.stdout)
    rows = [line.split()[1:] for line in run.stdout.splitlines() if line.startswith("arc ")]
    lib = [line.split()[1:] for line in run.stdout.splitlines() if line.startswith("lib ")]
    check_arcs(["\t".join([*r[:2], "combinational", *r[2:]]) for r in rows],
               ["\t".join([*r[:2], "combinational", *r[2:]]) for r in lib])
    return rows


def graph(design, stage, liberty, load_ff):
    """Treat each relay D as a capture pin and the previous bank's X as a launch."""
    cells = design["cells"]
    inputs = design["inputs"] if not stage else [
        c["pins"]["X"] for c in cells if c["stage"] == stage - 1 and c["type"] == mapper.RELAY]
    data = [c for c in cells if c["stage"] == stage and c["name"].startswith("g")]
    relays = [c for c in cells if c["stage"] == stage and c["type"] == mapper.RELAY]
    # A direct bypass is already a launch port. Keep its zero-delay D arc below.
    outputs = [c["pins"]["D"] for c in relays if c["pins"]["D"] not in inputs]
    if not relays:
        raise ValueError(f"stage {stage} needs relay outputs")
    drivers = {net: net for net in inputs}
    loads = {}
    guard = {}
    for c in data:
        pin = mapper.output_pin(c["type"])
        output = c["name"] + "/" + pin
        drivers[c["pins"][pin]] = output
        guard[output] = 0
        loads.update({c["name"] + "/" + p: net for p, net in c["pins"].items() if p != pin})
    launch = {(net, edge): (0, 0) for net in inputs for edge in EDGES}
    arcs = defaultdict(list)
    transition = {"^": "rise", "v": "fall"}
    seen = set()
    rows = extract(data, inputs, outputs, liberty, stage, load_ff) if data else []
    for src, dst, edge, out, _, early, late in rows:
        arcs[dst, transition[out]].append(Arc((drivers[loads[src]], transition[edge]), src,
                                              float(early) * 1e12, float(late) * 1e12))
        seen.add(src)
    if seen != loads.keys() or set(arcs) != {(p, e) for p in guard for e in EDGES}:
        raise ValueError(f"stage {stage} has incomplete timing coverage")
    endpoints = {}
    for c in relays:
        sink = c["name"] + "/D"
        for edge in EDGES:
            arcs[sink, edge].append(Arc((drivers[c["pins"]["D"]], edge), sink, 0, 0))
            endpoints[sink, edge] = (0, 0, 0)
    return Graph(f"stage{stage}", launch, dict(arcs), guard, endpoints, 0)


def bounds(g):
    times = g.arrivals([])
    first = floor(min(times[p][0] for p in g.endpoints))
    last = ceil(max(times[p][1] for p in g.endpoints))
    return dict(early_ps=first, late_ps=last, spread_ps=last - first)


def plan(g, spread, allowance, time_limit, cell):
    """Fit the arrivals into [deadline - spread, deadline] in local stage time."""
    deadline = bounds(g)["late_ps"] + allowance
    # The two-cycle solver compares arrival - latency against [T, 2T].
    # Translating its origin keeps the physical relay phase free to move.
    shifted = replace(g, endpoints=dict.fromkeys(g.endpoints, (deadline - 2 * spread, 0, 0)))
    counts = optimize({g.name: shifted}, {g.name: (spread, 0)},
                      {g.name: delay(cell, CORNERS[0])}, time_limit=time_limit)
    return [dict(sink=sink, count=count, cell=mapper.PREFIX + cell) for sink, count in counts.items()]


def insert(design, edits, *, first_id=0):
    """Insert serial segments immediately before their load in topological order."""
    cells = {c["name"]: c for c in design["cells"]}
    before = defaultdict(list)
    for i, edit in enumerate(edits, first_id):
        name, pin = edit["sink"].split("/")
        cell = cells[name]
        if pin != "D" and not name.startswith("g"):
            raise ValueError(f"unexpected data load {name}/{pin}")
        net = cell["pins"][pin]
        for j in range(edit["count"]):
            inst = f"gdelay_{i}_{j}"
            if inst in cells:
                raise ValueError(f"reused delay instance {inst}")
            wire = inst + "_x"
            before[name].append(dict(name=inst, type=edit["cell"].removeprefix(mapper.PREFIX),
                                     stage=cell["stage"], pins=dict(A=net, X=wire)))
            net = wire
        cell["pins"][pin] = net
    design["cells"] = [c for name, cell in cells.items() for c in (*before[name], cell)]


def balance(base, out, liberty, spread=None, allowance=40, time_limit=5, load_ff=1.8,
            cell="clkdlybuf4s25_1", *, skip_first=False, first_spread=None):
    if first_spread is not None and (skip_first or first_spread <= 0):
        raise ValueError("a first-stage spread must be positive and requires input balancing")
    if (spread is not None and spread <= 0) or allowance < 0 or time_limit <= 0 or load_ff <= 0:
        raise ValueError("expected positive spread, solver time and load, and nonnegative allowance")
    design = json.loads((base / "design.json").read_text())
    if "evaluates" not in design or any(c["name"].startswith("gdelay_") for c in design["cells"]):
        raise ValueError("expected a fresh pulse mapping")
    mapped = mapper.verilog("dot4_sr", design["inputs"] + design["phases"] + design["evaluates"],
                            design["outputs"], design["cells"])
    if (base / "mapped.v").read_text() != mapped:
        raise ValueError("design.json differs from mapped.v")
    if liberty.name != mapper.TT or any(
            sha256(p.read_bytes()).hexdigest() != design["sha256"][p.name]
            for p in (mapper.RTL, liberty, base / "mapped.v")):
        raise ValueError("mapping or library hash mismatch")
    stages = range(len(design["phases"]))
    report, edits = [], []
    for stage in stages:
        g = graph(design, stage, liberty, load_ff)
        original = bounds(g)
        target = spread if spread is not None else max(600, ceil(original["spread_ps"] * FRACTIONS[cell]))
        if stage == 0:
            if skip_first:
                target = original["spread_ps"]
            elif first_spread is not None:
                target = first_spread
        report.append(dict(stage=stage, target_ps=target, before=original))
        if original["spread_ps"] > target:
            edits.extend(plan(g, target, allowance, time_limit, cell))
    insert(design, edits)
    for stage in stages:
        after = bounds(graph(design, stage, liberty, load_ff))
        report[stage]["after"] = after
        if after["spread_ps"] > report[stage]["target_ps"]:
            raise ValueError(f"stage {stage} missed spread target after reloading the edited gates")
        if after["late_ps"] > report[stage]["before"]["late_ps"] + allowance:
            raise ValueError(f"stage {stage} exceeded the late allowance after editing")
    out.mkdir(parents=True, exist_ok=False)
    for filename in ("small.lib", "source.v"):
        shutil.copyfile(base / filename, out / filename)
    mapper.emit(out, design)
    mapper.prove(out, design, liberty)
    digest = sha256((out / "mapped.v").read_bytes()).hexdigest()
    result = dict(base_sha256=design["sha256"]["mapped.v"], mapped_sha256=digest, stages=report,
                  delay_area_um2=delay_area(dict(edits=edits)), edits=edits,
                  allowance_ps=allowance, load_ff=load_ff, cell=cell, skip_first=skip_first)
    design["sha256"]["mapped.v"] = digest
    (out / "balance.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "design.json").write_text(json.dumps(design, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="directory produced by map --pulse")
    parser.add_argument("out", type=Path, help="fresh output directory")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    parser.add_argument("--spread-ps", type=int, help="maximum modeled arrival spread per bank")
    parser.add_argument("--allowance-ps", type=int, default=40, help="extra late budget in ps")
    parser.add_argument("--time-limit", type=int, default=5, help="solver seconds per bank")
    parser.add_argument("--load-ff", type=float, default=1.8, help="relay D capacitance in fF")
    parser.add_argument("--cell", choices=FRACTIONS, default="clkdlybuf4s25_1")
    first = parser.add_mutually_exclusive_group()
    first.add_argument("--skip-first", action="store_true", help="only pad stages after the primary inputs")
    first.add_argument("--first-spread-ps", type=int, help="separate arrival spread for the input to first FAST bank")
    args = parser.parse_args()
    result = balance(args.base, args.out, args.liberty, args.spread_ps, args.allowance_ps,
                     args.time_limit, args.load_ff, args.cell, skip_first=args.skip_first,
                     first_spread=args.first_spread_ps)
    print(json.dumps(result["stages"], indent=2))
    print(f"Delay area {result['delay_area_um2']} µm²")


if __name__ == "__main__":
    main()
