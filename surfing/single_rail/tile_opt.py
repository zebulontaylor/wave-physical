"""Reassign first-bank E loads across a routed tile using a common launch budget.

Run from wave-physical after routing and training the source tile.

python3 -B -m surfing.single_rail.tile_opt tile trial/training candidate
python3 -B -m surfing.single_rail.route candidate --util 0.46 --threads 4

The candidate needs a fresh route, proof and transient. The projected period
uses the source placement and training trace to rank changes before routing.
"""

import argparse
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.tile.trace import payload_sha256, read_raw
from surfing.wires.report import digest

from . import evidence, fit_banks, map as mapper, pulse_groups, pulse_schedule
from . import route, tile_check, tile_map, tile_vectors, tile_verify, wire_estimate


CAPS_FF = (1.4, 1.4, 3.4)
FANOUT_LIMIT = 8


def training(folder, summary):
    """Recover guarded D windows from the passing training burst of this route."""
    if folder.name != "training" or "holdout" in folder.parts or "holdout" in folder.resolve().parts:
        raise ValueError("expected the training directory")
    meta = json.loads((folder / "meta.json").read_text())
    report = json.loads((folder / "results.json").read_text())
    raw = folder / "trace.raw"
    schedule = meta["schedule"]
    if (meta["route_sha256"] != summary["sha256"]
            or meta["sha256"] != report["sha256"]
            or any(digest(folder / name) != value for name, value in meta["sha256"].items())
            or meta["words"] != [word for word, _ in tile_vectors.stimuli()["training"]]
            or meta["launches_ps"] != [meta["period_ps"] * i for i in range(1, len(meta["words"]) + 1)]
            or meta["corner"] != "tt" or meta["temperature_c"] != 25 or meta["supply_v"] != 1.8
            or schedule != json.loads((folder.parent / "schedule.json").read_text())
            or report["verdict"] != "pass" or payload_sha256(raw) != report["samples_sha256"]):
        raise ValueError("training does not match the routed tile")
    fit_banks._validate_schedule(meta)
    first = {}
    banks, audit = fit_banks._measure(
        meta, *read_raw(raw, meta["stop_ps"]), first_inputs=first, audit_fn=tile_check.audit)
    if audit["verdict"] != "pass" or audit["read_ps"] != report["read_ps"]:
        raise ValueError("training trace failed replay")
    return banks, first, schedule, report["samples_sha256"]


def _estimate(design, liberty, placement):
    """Use the same prior placement for every candidate, including the parent."""
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        tile_map.emit(folder, design)
        path = folder / "design.json"
        spef = wire_estimate.write_spef(path, folder / "estimate.spef", placement=placement)
        return pulse_schedule.estimate(path, liberty, spef, cap_ff=CAPS_FF)


def _slacks(bounds, schedule):
    return [{row["name"]: row["slack_ps"] for row in bank}
            for bank in pulse_schedule.slacks(bounds, schedule)]


def project(banks, first, before, after, width):
    """Apply estimated wire and load changes to the measured timing constraints.

    The first bank retains the per-relay D windows. For later banks, shift the
    measured worst setup and hold by the change in the corresponding bank
    extrema. Keep the measured FAST recovery and X deadlines as estimates
    while screening. Refit the shared offsets after each change.
    """
    updated = []
    for stage, (bank, old, new) in enumerate(zip(banks, before, after, strict=True)):
        if old.keys() != new.keys() or (stage == 0 and old.keys() != first.keys()):
            raise ValueError("relay inventory changed")
        if stage == 0:
            setup = max(first[n][0] + old[n]["setup"] - new[n]["setup"] for n in old)
            hold = max(first[n][1] + old[n]["hold"] - new[n]["hold"] for n in old)
        else:
            setup = bank.setup + (min(r["setup"] for r in old.values())
                                  - min(r["setup"] for r in new.values()))
            hold = bank.hold + (min(r["hold"] for r in old.values())
                                - min(r["hold"] for r in new.values()))
        if any(r["lead"] < 0 for r in new.values()):
            return None
        updated.append(replace(bank, setup=setup, hold=hold))
    return fit_banks.solve(updated, width)[0]["min_period_ps"]


def _proposals(design, first, bank):
    """Move late data onto an existing slower E branch in the same dot."""
    relays, groups, fanout = pulse_groups._trees(design)
    opening = {row["name"]: row["eval_opening_ps"] for row in bank["relays"]}
    for name in sorted(first, key=lambda n: (-first[n][0], n)):
        source = relays[name]["pins"]["E"]
        leaves = groups[0, "E", pulse_groups._local(name)]
        if len(leaves[source]) <= 1:
            continue
        # A later opening reduces setup cost but consumes hold margin.
        choices = [(opening[loads[0]], net) for net, loads in leaves.items()
                   if loads and fanout[net] < FANOUT_LIMIT and opening[loads[0]] > opening[name]]
        if choices:
            _, target = max(choices)
            yield {"relay": name, "from": source, "to": target}
            fanout[target] += 1
            leaves[source].remove(name)


def optimize(source, samples, out):
    """Rank cumulative E reassignments against the whole tile's fitted period."""
    summary, _ = evidence.inventory(source)
    design, _ = tile_verify.load(source)
    banks, first, schedule, trace = training(samples, summary)
    liberty = Path(os.environ.get("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT
    if digest(liberty) != summary["platform_sha256"][mapper.TT]:
        raise ValueError("timing library differs from the routed tile")
    placement = source / "route/placement.json"
    width = schedule["eval_width_ps"]
    bounds = _estimate(design, liberty, placement)
    before = _slacks(bounds, schedule)
    baseline = fit_banks.solve(banks, width)[0]["min_period_ps"]
    best = baseline
    selected, trials, changes = None, [], []
    for change in _proposals(design, first, bounds[0]):
        candidate = deepcopy(design)
        move = dict(kind="pulse", stage=0, pin="E", changes=changes + [change],
                    fanout_limit=FANOUT_LIMIT)
        pulse_groups.regroup(candidate, move)
        after = _slacks(_estimate(candidate, liberty, placement), schedule)
        period = project(banks, first, before, after, width)
        trials.append(dict(change=change, projected_min_period_ps=period))
        if period is None or period >= best:
            break
        best, selected = period, candidate
        changes.append(change)
    if selected is None:
        raise ValueError("no E reassignment improved the projected period")
    tile_map.emit(out, selected)
    report = dict(source_sha256=summary["sha256"], training_sha256=trace,
                  mapped_sha256=selected["sha256"]["mapped.v"], changes=changes, trials=trials,
                  training_min_period_ps=baseline, projected_min_period_ps=best)
    route.write_json(out / "optimization.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("samples", type=Path, help="source tile training directory")
    parser.add_argument("out", type=Path)
    report = optimize(**vars(parser.parse_args()))
    print(f"{len(report['changes'])} E changes, fitted {report['training_min_period_ps']} ps, "
          f"projected {report['projected_min_period_ps']} ps")


if __name__ == "__main__":
    main()
