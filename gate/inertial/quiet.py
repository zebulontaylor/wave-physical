#!/usr/bin/env python3
"""Rank possible pulse cancellations at consumers of mapped SKY130 outputs."""

import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT.parent / "wave-eda"), str(ROOT / "scripts")]
from replay import routed
from screen import internals
from timing.window import unique_keys, validate


def arrivals(path, rows):
    """Keep the original min-rise, min-fall, max-rise, max-fall in fs."""
    expected = {row["name"]: row for row in rows}
    for row in internals(path, set(expected), 0):
        if any(row[k] != expected[row["name"]][k] for k in ("early_ps", "late_ps")):
            raise ValueError(f"{path} disagrees with timing.json at {row['name']}")
    result = {}
    for line in path.read_text().splitlines():
        name, *times = line.split()
        if name in expected:
            result[name] = tuple(round(Decimal(t) * 1_000_000) for t in times)
    return result


def inspect(circuit, internal, period_ps, uncertainty_ps, edges=None):
    """Compare each branch separately. Other inputs to a consumer are held fixed."""
    if period_ps <= 0:
        raise ValueError("period must be positive")
    timing = {row["name"]: row for row in internal}
    # The importer represents both a cell and each of its input wires as nodes.
    cells = {n.name: n for n in circuit.nodes if n.name.endswith(("/X", "/Y"))}
    if not timing or timing.keys() != cells.keys():
        raise ValueError(f"STA and SDF outputs differ or are empty: {sorted(timing.keys() ^ cells.keys())}")
    costs = {}
    for cell in cells.values():
        states = 1 << len(cell.inputs)
        for i, sink in enumerate(cell.inputs):
            arcs = cell.delays[i * states:(i + 1) * states]
            # Keep both polarities. Different conditions can set the two maxima.
            costs[sink] = cell, tuple(max(edge) for edge in zip(*arcs))

    branches = []
    for wire in circuit.nodes:
        if wire.name in cells:
            continue
        source, = wire.inputs
        if source in circuit.sources:
            continue
        row = timing[source]
        quiet = 1000 * (period_ps + row["early_ps"] - row["late_ps"] - uncertainty_ps)
        # An earlier wave can use the slower wire edge and the next the faster one.
        spread = abs(wire.delays[0][0] - wire.delays[0][1])
        available = quiet - spread
        item = dict(source=source, sink=wire.name, quiet_fs=quiet, wire_spread_fs=spread,
                    guard_slack_fs=quiet - 1000 * row["guard_ps"])
        if wire.name not in circuit.receivers:
            cell, (rise, fall) = costs[wire.name]
            high = low = available
            if edges is not None and len(cell.inputs) == 1 and cell.lut in (1, 2):
                er, ef, lr, lf = edges[source]
                wr, wf = wire.delays[0]
                interval = 1000 * (period_ps - uncertainty_ps)
                high = interval + ef + wf - lr - wr
                low = interval + er + wr - lf - wf
                if cell.lut == 1:  # A falling input schedules a rising inverter output.
                    high, low = low, high
            margin = min(high - rise, low - fall)
            item.update(rise_fs=rise, fall_fs=fall, available_rise_fs=high,
                        available_fall_fs=low, margin_fs=margin,
                        nominal_threshold_fs=1000 * (period_ps - uncertainty_ps) - margin)
        branches.append(item)
    if {b["source"] for b in branches} != timing.keys():
        raise ValueError("mapped output without a consumer")
    return sorted(branches, key=lambda b: ("margin_fs" not in b, b.get("margin_fs", 0),
                                           b["source"], b["sink"]))


def report(trial, tag, period_ps, directional=False):
    manifest = json.loads((trial / "manifest.json").read_text(), object_pairs_hook=unique_keys)
    timing, sdf = trial / "timing.json", trial / f"{tag}.sdf"
    for path, digest in ((timing, manifest["sha256"][timing.name]),
                         (sdf, manifest["annotation"][tag]["sdf_sha256"]),
                         (routed.LIB, manifest["source_sha256"][routed.LIB.name])):
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{path} differs from the trial manifest")
    data = json.loads(timing.read_text(), object_pairs_hook=unique_keys)
    validate(data)
    corner, = [c for c in data["corners"] if c["name"].startswith(tag + "_")]
    rows = corner.get("internal", [])
    edges = None
    if directional:
        path = ROOT / manifest["route"] / corner["name"] / "internal.tsv"
        edges = arrivals(path, rows)
    branches = inspect(routed.load(sdf), rows, period_ps, data["uncertainty_ps"], edges)
    margins = [b["margin_fs"] for b in branches if "margin_fs" in b]
    return dict(top=manifest["top"], corner=corner["name"], period_ps=period_ps, directional=directional,
                uncertainty_ps=data["uncertainty_ps"], outputs=len(rows),
                flagged=sum(m <= 0 for m in margins), branches=branches)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path, help="exported directory under build/gate")
    parser.add_argument("corner", choices=["tt", "ff", "ss"])
    parser.add_argument("period_ps", type=int)
    parser.add_argument("--directional", action="store_true",
                        help="use routed internal.tsv for buffer and inverter polarities")
    parser.add_argument("--json", action="store_true", help="include every branch")
    args = parser.parse_args()
    try:
        result = report(args.trial, args.corner, args.period_ps, args.directional)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(result, indent=2))
        return
    print(f"{result['top']} {result['corner']} at {args.period_ps} ps, "
          f"{result['outputs']} outputs, {result['flagged']} branches at risk")
    worst = result["branches"][0]
    if "margin_fs" in worst:
        print(f"Largest nominal threshold {worst['nominal_threshold_fs']} fs, "
              f"uncertainty {result['uncertainty_ps']} ps")
        print("Source -> consumer    Limiting edge    Available (fs)    Delay (fs)    Margin (fs)")
        for b in result["branches"][:max(1, result["flagged"])]:
            edge = "rise" if b["available_rise_fs"] - b["rise_fs"] == b["margin_fs"] else "fall"
            delay = b[edge + "_fs"]
            print(f"{b['source']} -> {b['sink']}  {edge}  {delay + b['margin_fs']:>10}  "
                  f"{delay:>10}  {b['margin_fs']:>10}")


if __name__ == "__main__":
    main()
