"""Pad first-bank inputs that lose the next-word hold margin on a routed carry burst."""

import argparse
from math import ceil
import os
from pathlib import Path
import shutil

from . import balance, fit_banks, map as mapper
from .evidence import inventory
from .route import write_json
from ..compile_dot.fast_dot import read
from ..wires.report import digest


def branches(inputs, period, margin, cell):
    """Choose the fewest endpoint delays at the earliest guarded evaluation."""
    if period <= 0 or margin < 0 or not inputs:
        raise ValueError("expected a positive period, input intervals and nonnegative margin")
    delay = balance.delay(cell, balance.CORNERS[0])
    early, late = min(delay.values()), max(delay.values())
    start = ceil(max(setup for setup, _ in inputs.values()) + margin)
    edits = []
    for name, (setup, hold) in sorted(inputs.items()):
        # One delay moves both ends of D's valid interval later. Guard
        # against the fastest shift on hold and the slowest on setup.
        count = max(0, ceil((start + hold + margin - period) / early))
        if setup + count * late + margin > start:
            raise ValueError(f"delay on {name} would miss setup at {start} ps")
        if count:
            edits.append(dict(sink=name + "/D", count=count, cell=mapper.PREFIX + cell))
    return start, edits


def apply_target(variant, target):
    """Reuse input padding only when the first section is identical."""
    design = read(target / "design.json")
    report = read(target / "balance.json")
    if variant == target:
        return design, report
    source = read(variant / "design.json")
    original = read(variant / "balance.json")
    if (report["base_sha256"] != original["base_sha256"] or
            report["cell"] != original["cell"] or report["load_ff"] != original["load_ff"] or
            report["stages"][0] != original["stages"][0] or
            [c for c in source["cells"] if c["stage"] == 0] !=
            [c for c in design["cells"] if c["stage"] == 0]):
        raise ValueError("input feedback requires the same first section")
    return design, report


def repair(variant, training, out, liberty, period, margin=25, *, apply_to=None):
    """Recheck the proposed edit set after remapping the individual loads."""
    route, _ = inventory(variant)
    target = apply_to or variant
    design, report = apply_target(variant, target)
    if (digest(liberty) != design["sha256"][mapper.TT] or
            report["mapped_sha256"] != digest(target / "mapped.v") or
            report["mapped_sha256"] != design["sha256"]["mapped.v"]):
        raise ValueError("wrong timing library or input netlist")
    inputs = {}
    calibrated = fit_banks.fit(training, first_inputs=inputs)["calibration"]
    if calibrated["route_sha256"] != route["sha256"] or calibrated["corner"] != "tt":
        raise ValueError("expected a TT trace from this route")
    relays = {c["name"] for c in design["cells"] if c["type"] == mapper.RELAY and c["stage"] == 0}
    if set(inputs) != relays:
        raise ValueError("missing or unexpected first-bank sample")
    start, edits = branches(inputs, period, margin, report["cell"])
    if not edits:
        raise ValueError("no first-bank edits needed")
    balance.insert(design, edits, first_id=len(report["edits"]))
    stage = report["stages"][0]
    after = balance.bounds(balance.graph(design, 0, liberty, report["load_ff"]))
    if after["late_ps"] > stage["before"]["late_ps"] + report["allowance_ps"]:
        raise ValueError("feedback edit exceeded the late allowance")
    report["feedback"] = dict(source_sha256=route["sha256"]["mapped.v"],
                              samples_sha256=calibrated["samples_sha256"],
                              before=stage["after"], edits=edits, target_ps=period,
                              margin_ps=margin, eval_ps=start)
    stage["after"] = after
    report["edits"].extend(edits)
    report["delay_area_um2"] = balance.delay_area(report)
    out.mkdir(parents=True, exist_ok=False)
    for filename in ("small.lib", "source.v"):
        shutil.copyfile(target / filename, out / filename)
    mapper.emit(out, design)
    mapper.prove(out, design, liberty)
    report["mapped_sha256"] = design["sha256"]["mapped.v"] = digest(out / "mapped.v")
    write_json(out / "balance.json", report)
    write_json(out / "design.json", design)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path)
    parser.add_argument("training", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--period", type=int, required=True, help="target spacing in ps")
    parser.add_argument("--margin", type=int, default=25, help="extra margin beyond the data guard in ps")
    parser.add_argument("--apply-to", type=Path, metavar="VARIANT",
                        help="use different padding after the same first bank, then reroute the output")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    args = parser.parse_args()
    report = repair(args.variant, args.training, args.out, args.liberty, args.period, args.margin,
                    apply_to=args.apply_to)
    print(report["feedback"])


if __name__ == "__main__":
    main()
