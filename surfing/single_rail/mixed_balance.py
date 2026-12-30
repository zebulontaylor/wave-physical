"""Choose short and long branch delays jointly across the pulse banks.

Run from wave-physical with a padded mapping, the TT Liberty and a fresh
output directory. Without --schedule, optimize the paired ideal-wire STA
windows. Pass a paired schedule or use --trace for each training burst to
steer the edits with per-relay feedback. The child needs a new route and
transient before its predicted margins can be treated as measurements.
"""

import argparse
from dataclasses import replace
import json
from math import floor, isfinite
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from . import balance, check, fit_banks, map as mapper, moves, pulse_check, pulse_schedule, screen, sizes
from ..tile.trace import payload_sha256, read_raw

CELLS = (moves.SHORT, moves.LONG)
STEPS = {kind: balance.delay(kind, balance.CORNERS[0]) for kind in CELLS}
AREA_LIMIT = 2321


def trace_slacks(bursts):
    """Take the worst guarded D margins over compatible training traces."""
    source = None
    rows = {}
    samples = {}
    topology = None
    for folder in map(Path, bursts):
        raw = folder / "trace.raw"
        if "holdout" in raw.resolve().parts or "holdout" in (folder / "meta.json").resolve().parts:
            raise ValueError("holdout is reserved for validation")
        meta = json.loads((folder / "meta.json").read_text())
        fit_banks._validate_schedule(meta)
        axes = tuple(meta[k] for k in ("route_sha256", "schedule", "corner", "supply_v", "step_ps"))
        if meta["corner"] != "tt" or (source is not None and source != axes):
            raise ValueError("expected compatible TT bursts from the same route and schedule")
        source = axes
        relays = [[pulse["name"] for pulse in stage["pulses"]] for stage in meta["stages"]]
        if topology is not None and relays != topology:
            raise ValueError("inconsistent relay coverage in training bursts")
        topology = relays
        time, volts = read_raw(raw, meta["stop_ps"])
        audit = pulse_check.audit(meta, time, volts)
        if set(audit["errors"]) - {"d"} or audit["observed_words"] != audit["expected_words"]:
            raise ValueError(f"invalid timing feedback from {folder}: {audit['errors']}")
        samples[str(folder)] = payload_sha256(raw)
        for stage in meta["stages"]:
            clocks = pulse_check.clocks(stage, meta["launches_ps"], meta["period_ps"],
                                        time, volts, meta["supply_v"], None)
            for pulse in stage["pulses"]:
                slack = rows.setdefault(pulse["name"], dict(setup=float("inf"), hold=float("inf")))
                for bit, edge in zip(pulse["values"], clocks[pulse["e"]], strict=True):
                    opening, rise, fall, closing = edge
                    band = check.settled(time, volts[pulse["d"]], bit, rise, fall, meta["supply_v"])
                    if band is None:
                        raise ValueError(f"no stable D interval at {pulse['name']}")
                    slack["setup"] = min(slack["setup"], opening - band[0] - meta["guard_ps"])
                    slack["hold"] = min(slack["hold"], band[1] - closing - meta["guard_ps"])
    if source is None:
        raise ValueError("expected at least one training burst")
    stages = [dict(relays=[dict(name=p["name"], slack_ps=rows[p["name"]])
                          for p in stage["pulses"]]) for stage in meta["stages"]]
    return dict(period_ps=meta["period_ps"], guard_ps=meta["guard_ps"], stages=stages,
                eval_width_ps=meta["schedule"]["eval_width_ps"],
                mapped_sha256=meta["route_sha256"]["mapped.v"], samples_sha256=samples)


def _feedback(graphs, schedule, guard_ps):
    """Translate source slacks to the requested guard and verify relay coverage."""
    delta = guard_ps - schedule.get("guard_ps", guard_ps)
    result = []
    for graph, stage in zip(graphs, schedule["stages"], strict=True):
        rows = {}
        for row in stage["relays"]:
            pin = row["name"] + "/D"
            if pin in rows:
                raise ValueError(f"duplicate relay {pin}")
            slack = row["slack_ps"]
            rows[pin] = {key: slack[key] - delta for key in ("setup", "hold", "clear") if key in slack}
            if not {"setup", "hold"} <= rows[pin].keys() or not all(map(isfinite, rows[pin].values())):
                raise ValueError(f"invalid data slacks for {pin}")
        if rows.keys() != {pin for pin, _ in graph.endpoints}:
            raise ValueError("feedback does not cover every relay in its bank")
        result.append(rows)
    return result


def _windows(graph, chains):
    """Keep both transition extrema and include any serial branch delays."""
    def padded(arc):
        step = sum(STEPS[kind][arc.source[1]] for kind in chains.get(arc.sink, ()))
        return replace(arc, early=arc.early + step, late=arc.late + step)

    # Fold a chain into its load arc. This also handles banks made entirely
    # of direct bypasses, which have no existing internal gates.
    if chains:
        inputs = {node: [padded(arc) for arc in arcs] for node, arcs in graph.inputs.items()}
        graph = replace(graph, inputs=inputs)
    times = graph.arrivals([])
    return {pin: (min(times[pin, edge][0] for edge in balance.EDGES),
                  max(times[pin, edge][1] for edge in balance.EDGES))
            for pin, _ in graph.endpoints}


def _project(before, after, slacks):
    """Apply STA arrival changes to guarded source windows at fixed root offsets."""
    result = {}
    for pin, slack in slacks.items():
        early = after[pin][0] - before[pin][0]
        late = after[pin][1] - before[pin][1]
        result[pin] = {key: value + (early if key == "hold" else -late)
                       for key, value in slack.items()}
    return result


def _solve(graphs, chains, slacks, budget, separation, time_limit):
    """Maximize each bank's worst guarded margin under one shared cell budget."""
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import coo_matrix

    bounds, costs, integer = [], [], []
    rows, cols, data, limits = [], [], [], []

    def variable(low, high, cost=0, discrete=False):
        bounds.append((low, high))
        costs.append(cost)
        integer.append(discrete)
        return len(bounds) - 1

    def limit(terms, high):
        for col, weight in terms:
            rows.append(len(limits))
            cols.append(col)
            data.append(weight)
        limits.append(high)

    sinks = sorted({a.sink for graph in graphs for arcs in graph.inputs.values() for a in arcs})
    if not chains.keys() <= set(sinks):
        raise ValueError("existing delay outside the data graph")
    counts = {}
    for sink in sinks:
        old = chains.get(sink, [])
        for kind in CELLS:
            # Charge 0.25 ps for each inserted or removed cell.
            # Keep the optimization bounded even on a direct relay bypass.
            n = old.count(kind)
            count = variable(0, max(2, n), .25, True)
            counts[sink, kind] = count
            if n:
                retained = variable(0, n, -.5)
                limit([(retained, 1), (count, -1)], 0)
    limit([(col, 1) for col in counts.values()], budget)

    for graph, bank in zip(graphs, slacks, strict=True):
        old = _windows(graph, chains)
        worst = variable(0, np.inf, -1)
        times = {}
        for node in sorted(graph.inputs.keys() | graph.launch.keys()):
            for side in (0, 1):
                value = graph.launch[node][side] if node in graph.launch else None
                times[node, side] = variable(value, value) if value is not None else variable(0, np.inf)
        for node, arcs in graph.inputs.items():
            for arc in arcs:
                # Early cannot exceed any path. Late must cover every path.
                for side, sign, delay in ((0, 1, arc.early), (1, -1, arc.late)):
                    terms = [(times[node, side], sign), (times[arc.source, side], -sign)]
                    terms.extend((counts[arc.sink, kind], -sign * STEPS[kind][arc.source[1]])
                                 for kind in CELLS)
                    limit(terms, sign * delay)
        for pin in graph.guard:
            for e in balance.EDGES:
                for l in balance.EDGES:
                    limit([(times[(pin, l), 1], 1), (times[(pin, e), 0], -1)], separation)
        # Within a serial segment, the difference between two edge times
        # changes linearly. Its maximum occurs at one of the two ends.
        drivers = {a.sink: a.source[0] for arcs in graph.inputs.values() for a in arcs}
        for sink, pin in drivers.items():
            for e, l in (balance.EDGES, reversed(balance.EDGES)):
                terms = [(times[(pin, l), 1], 1), (times[(pin, e), 0], -1)]
                for kind in CELLS:
                    terms.append((counts[sink, kind], STEPS[kind][l] - STEPS[kind][e]))
                    limit(terms, separation)
        for pin, slack in bank.items():
            early, late = old[pin]
            # A fixed critical path can pin the worst margin at zero. Also
            # reward progress on other tight pins, up to 100 ps of reserve.
            margin = variable(0, 100, -.1)
            limit([(worst, 1), (margin, -1)], 0)
            for edge in balance.EDGES:
                limit([(margin, 1), (times[(pin, edge), 0], -1)], slack["hold"] - early)
                limit([(margin, 1), (times[(pin, edge), 1], 1)],
                      min(slack["setup"], slack.get("clear", np.inf)) + late)

    matrix = coo_matrix((data, (rows, cols)), shape=(len(limits), len(bounds))).tocsc()
    result = milp(costs, integrality=integer, bounds=Bounds(*zip(*bounds)),
                  constraints=LinearConstraint(matrix, -np.inf, limits),
                  options=dict(time_limit=time_limit, mip_rel_gap=.01))
    if not result.success or result.x is None:
        return None
    new = {}
    for sink in sinks:
        chain = [kind for kind in CELLS for _ in range(round(result.x[counts[sink, kind]]))]
        if chain:
            original = chains.get(sink, [])
            new[sink] = original if sorted(chain) == sorted(original) else chain
    if sum(map(len, new.values())) > budget:
        raise ValueError("solver exceeded delay budget")
    for graph, bank in zip(graphs, slacks, strict=True):
        projected = _project(_windows(graph, chains), _windows(graph, new), bank)
        if min(value for row in projected.values() for value in row.values()) < -1e-5:
            raise ValueError("integer delays missed a guarded endpoint")
    return new


def propose(parent, schedule, liberty, *, area_limit=AREA_LIMIT, guard_ps=30, time_limit=3):
    """Return a batch for moves.apply, or None when no guarded change was found."""
    parent, liberty = Path(parent), Path(liberty)
    if not all(isfinite(v) and v > 0 for v in (area_limit, guard_ps, time_limit)):
        raise ValueError("expected positive area, guard and time limits")
    design, report = moves._load(parent, liberty)
    digest = design["sha256"]["mapped.v"]
    if schedule is None:
        schedule = pulse_schedule.choose(pulse_schedule.estimate(parent / "design.json", liberty),
                                         guard_ps=guard_ps)
    elif schedule.get("mapped_sha256") != digest:
        raise ValueError("feedback belongs to another mapping")
    chains = moves._unpad(design, report)
    graphs = [balance.graph(design, i, liberty, report.get("load_ff", 1.8))
              for i in range(len(design["banks"]))]
    slacks = _feedback(graphs, schedule, guard_ps)
    with TemporaryDirectory() as tmp:
        areas = sizes.write_library(Path(tmp), liberty)
    areas[mapper.RELAY] = screen.relay_area(screen.LEF)
    if areas[moves.SHORT] != areas[moves.LONG]:
        raise ValueError("expected equal-area short and long cells")
    fixed = sum(areas[cell["type"]] for cell in design["cells"])
    budget = floor((area_limit - fixed + 1e-6) / areas[moves.SHORT])
    if budget < 0:
        return None
    separation = schedule["period_ps"] - guard_ps
    if not isfinite(separation) or separation <= 0:
        raise ValueError("period must exceed the data guard")
    new = _solve(graphs, chains, slacks, budget, separation, time_limit)
    if new is None:
        return None
    changes = [dict(kind="pad", target=sink, chain=new.get(sink, []))
               for sink in sorted(chains.keys() | new.keys()) if new.get(sink) != chains.get(sink)]
    if not changes:
        return None
    return dict(kind="batch", moves=changes, mapped_sha256=digest, guard_ps=guard_ps,
                area_limit=area_limit,
                period_ps=schedule["period_ps"], slacks=slacks,
                eval_width_ps=schedule.get("eval_width_ps", 200),
                estimated_pin_caps_ff=schedule.get("estimated_pin_caps_ff", {}),
                samples_sha256=schedule.get("samples_sha256", {}))


def _paired_projection(source, candidate, bank, first):
    """Include the change in output slew and each relay's local E timing."""
    old = {row["name"] + "/D": row for row in source["relays"]}
    new = {row["name"] + "/D": row for row in candidate["relays"]}
    if old.keys() != new.keys() or old.keys() != bank.keys():
        raise ValueError("paired timing changed relay coverage")
    result = {}
    for pin, slack in bank.items():
        def shift(key):
            return new[pin][key] - old[pin][key]

        opening = shift("eval_opening_ps")
        earliest = shift("first_ps" if first else "reset_first_ps")
        result[pin] = dict(setup=slack["setup"] + opening - shift("settled_ps"),
                           hold=slack["hold"] + earliest - shift("eval_closing_ps"))
        if "clear" in slack:
            result[pin]["clear"] = slack["clear"] + opening - shift("reset_settled_ps")
    return result


def apply(parent, out, liberty, move, *, area_limit=AREA_LIMIT, guard_ps=30, prove=True):
    """Recheck the new mapping. A sweep can defer ABC until selecting finalists."""
    parent, out, liberty = Path(parent), Path(out), Path(liberty)
    design, report = moves._load(parent, liberty)
    if move["mapped_sha256"] != design["sha256"]["mapped.v"] or move["guard_ps"] != guard_ps:
        raise ValueError("proposal uses a different mapping or data guard")
    if len(move["slacks"]) != len(design["banks"]):
        raise ValueError("proposal must cover every bank")
    if not all(change["kind"] == "pad" for change in move["moves"]):
        raise ValueError("expected only branch delays")
    if (not all(isfinite(v) and v > 0 for v in (area_limit, guard_ps, move["period_ps"])) or
            move["period_ps"] <= guard_ps):
        raise ValueError("invalid timing or area limit")
    for bank in move["slacks"]:
        for pin, slack in bank.items():
            if not {"setup", "hold"} <= slack.keys() or not all(map(isfinite, slack.values())):
                raise ValueError(f"invalid data slacks for {pin}")
    result = moves.apply(parent, out, liberty, move, prove=prove)
    if result["area_um2"] > min(area_limit, move["area_limit"]):
        raise ValueError("edited design exceeds area limit")
    edited, _ = moves._load(out, liberty)
    caps = move["estimated_pin_caps_ff"]
    loads = dict(cap_ff=tuple(caps[pin] for pin in ("D", "E", "FAST"))) if caps else {}
    source, candidate = [pulse_schedule.estimate(folder / "design.json", liberty, **loads)
                         for folder in (parent, out)]
    rows = []
    for i, bank in enumerate(move["slacks"]):
        before, after = [balance.graph(data, i, liberty, report.get("load_ff", 1.8))
                         for data in (design, edited)]
        old, new = _windows(before, {}), _windows(after, {})
        if old.keys() != new.keys() or old.keys() != bank.keys():
            raise ValueError("relay coverage changed after branch edits")
        projection = _project(old, new, bank)
        paired = _paired_projection(source[i], candidate[i], bank, i == 0)
        for margins in (projection, paired):
            for pin, slack in margins.items():
                if not all(isfinite(value) and value >= 0 for value in slack.values()):
                    raise ValueError(f"{pin} lost its guarded window after STA: {slack}")
        times = after.arrivals([])
        for pin in after.guard:
            span = max(times[pin, edge][1] for edge in balance.EDGES) - min(
                times[pin, edge][0] for edge in balance.EDGES)
            if span + guard_ps > move["period_ps"]:
                raise ValueError(f"internal separation failed at {pin}")
        rows.append(dict(stage=i, before_ps=old, after_ps=new, projected_slack_ps=projection,
                         paired_slack_ps=paired))
    width = move["eval_width_ps"]
    options = dict(guard_ps=guard_ps, eval_width_ps=width, calibrated=width < 180)
    original = pulse_schedule.choose(source, **options)
    plan = pulse_schedule.choose(candidate, **options)
    if caps:
        plan["estimated_pin_caps_ff"] = caps
    plan["mapped_sha256"] = result["mapped_sha256"]
    result["mixed"] = dict(area_limit_um2=area_limit, windows=rows,
                           original_ideal_min_period_ps=original["min_period_ps"],
                           ideal_min_period_ps=plan["min_period_ps"])
    (out / "balance.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "schedule.json").write_text(json.dumps(plan, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--schedule", type=Path)
    source.add_argument("--trace", type=Path, action="append")
    parser.add_argument("--area-limit", type=float, default=AREA_LIMIT)
    parser.add_argument("--guard-ps", type=int, default=30)
    parser.add_argument("--time-limit", type=float, default=3)
    args = parser.parse_args()
    schedule = None
    if args.trace:
        schedule = trace_slacks(args.trace)
    elif args.schedule:
        schedule = json.loads(args.schedule.read_text())
        if "mapped_sha256" not in schedule:
            parser.error("expected a schedule bound to mapped_sha256")
    options = dict(area_limit=args.area_limit, guard_ps=args.guard_ps)
    move = propose(args.parent, schedule, args.liberty, time_limit=args.time_limit, **options)
    if move is None:
        parser.error("no guarded branch changes found")
    result = apply(args.parent, args.out, args.liberty, move, **options)
    print(json.dumps(dict(moves=move["moves"], area_um2=result["area_um2"],
                          ideal_min_period_ps=result["mixed"]["ideal_min_period_ps"]), indent=2))


if __name__ == "__main__":
    main()
