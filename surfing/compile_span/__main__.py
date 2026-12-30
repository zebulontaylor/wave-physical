"""Compare a proved adjacent graph with one certified relay contraction."""

import argparse
from collections import Counter
import json
from math import isfinite
from pathlib import Path
import subprocess
import sys

from surfing.compile import check, emit
from surfing.extracted.run import simulate, stage
from surfing.wires.build import read_macros, SITE

from . import deck, plan, windows


def inventory(d):
    kinds = Counter(d["physical_kinds"].values())
    widths = {}
    for family, names in ((d["profile"], kinds.keys() & emit.ARITY.keys()),
                          ("narrow", kinds.keys() - emit.ARITY.keys())):
        read_macros(emit.library(family, names).read_text(), widths, names)
    area = sum(widths[k]*n for k, n in kinds.items())*SITE
    return dict(data=len(d["graph"]["nodes"]), relays=kinds["sbuf"], instances=kinds.total(),
                area_um2=round(area, 4))


def compare(g, runs, out, read_ps, *, measure_only=False, retain=0, **options):
    proof = plan.certificate(g)
    result = dict(name=g["name"], certificate=proof, status="pass" if runs else "structural")
    intervals = {}
    if runs:
        result.update(read_ps=read_ps, inputs={name: [x for x, _ in rows]
                                               for name, rows, shift in runs if not shift})
    for label, witness in (("base", plan.certificate(g, [])), ("skip", proof)):
        if not runs:
            result[label] = inventory(deck.design(g, [(0, emit.evaluate(g, 0)[1])]*2,
                                                   witness, **options))
            continue
        variants, common, moved = {}, {}, {}
        intervals[label] = common
        for name, rows, shift in runs:
            d = deck.design(g, rows, witness, shift=shift, **options)
            dest = out/f"{label}{name}"
            if not measure_only:
                stage(d, dest)
                simulate(dest)
            report = check.measure(d, dest, read_ps)
            saved = dest/"results.json"
            if measure_only:
                if json.loads(saved.read_text()) != json.loads(json.dumps(report)):
                    raise ValueError(f"remeasurement differs from {saved}")
            else:
                saved.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n")
            row = {k: report[k] for k in ("verdict", "errors", "samples_sha256", "deck_sha256",
                                           "common_q_bands_ps")}
            row["pj_per_launch"] = round(report["energy_pj"]/len(rows), 6)
            row["coverage"] = {k: report["coverage"][k] for k in
                               ("launches", "driver_events", "gate_input_pairs", "q_bits")}
            row["input_min_ps"] = {k: val["ps"] for k, val in report["inputs_at_half_supply"].items()}
            variants[name] = row
            if report["verdict"] == "pass":
                moved[shift] = windows.observe(d, dest/"trace.raw", common)
            else:
                result["status"] = "fail"
        summary = result[label] = dict(inventory(d), runs=variants, ngspice=report["ngspice"],
                                       includes_sha256=report["includes_sha256"])
        if all(v["verdict"] == "pass" for v in variants.values()):
            bounds = summary["windows"] = windows.limits(common)
            if any(row["width_ps"] <= 0 for row in bounds.values()):
                result["status"] = "fail"
            if 20 in moved:
                summary["motion"] = windows.motion(moved[-20], moved[20])
    if result["status"] == "pass":
        retained = windows.retention(intervals["base"], intervals["skip"], proof["removed"], retain)
        result["spacer_retained"] = retained
        if retained["below_required"]:
            result["status"] = "fail"
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("vectors", type=Path, nargs="?")
    p.add_argument("--report", type=Path, help="lowering report (default reports/GRAPH.json)")
    p.add_argument("--out", type=Path)
    p.add_argument("--corner", choices=emit.PERIOD_PS, default="tt")
    p.add_argument("--period", type=int, help="launch spacing in ps")
    p.add_argument("--read", type=float, help="common fixed Q read delay in ps")
    p.add_argument("--track", action="store_true", help="also move odd launch ramps by ±20 ps")
    p.add_argument("--holdout", type=Path, help="second, disjoint burst at nominal launch phase")
    p.add_argument("--retain-spacer-percent", type=float, default=0,
                   help="minimum fraction of each surviving gate's baseline spacer, in percent")
    p.add_argument("--measure-only", action="store_true")
    emit.profile_options(p)
    a = p.parse_args()
    if not 0 <= a.retain_spacer_percent <= 100:
        p.error("--retain-spacer-percent must be in [0, 100]")
    g = json.loads(a.graph.read_text())
    report = json.loads((a.report or a.graph.parent/"reports"/a.graph.name).read_text())
    plan.bind_source(g, report)
    runs = []
    if a.vectors:
        if not a.out or not a.read or not isfinite(a.read) or a.read <= check.GUARD_PS:
            p.error("simulation needs --out and a fixed --read above the receiver guard")
        rows = emit.vectors(a.vectors)
        for shift in ((0, -20, 20) if a.track else (0,)):
            runs.append((str(shift), rows, shift))
        if a.holdout:
            held = emit.vectors(a.holdout)
            if {w for w, _ in rows} & {w for w, _ in held}:
                p.error("holdout inputs overlap training")
            runs.append(("hold", held, 0))
        if not a.measure_only:
            a.out.mkdir(parents=True, exist_ok=False)
    elif a.track or a.holdout or a.measure_only or a.out or a.read is not None or a.retain_spacer_percent:
        p.error("simulation options need a vector file")
    result = compare(g, runs, a.out, a.read, measure_only=a.measure_only,
                     retain=a.retain_spacer_percent, period=a.period,
                     corner=a.corner, folded=not a.tight, weak=a.weak)
    result.update(source_proof=report["proof"], corner=a.corner,
                  period_ps=a.period if a.period is not None else emit.PERIOD_PS[a.corner],
                  profile="weak" if a.weak else "tight" if a.tight else "folded")
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(result["status"] == "fail")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, EOFError, KeyError, TypeError,
            subprocess.CalledProcessError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        sys.exit(2)
