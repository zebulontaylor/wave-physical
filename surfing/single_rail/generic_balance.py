"""Balance static paths between FAST banks with loaded TT timing estimates."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from math import floor, inf, isfinite
import re

from . import balance, generic_cost, generic_schedule, generic_structural, map as mapper, pulse_schedule
from .moves import LONG, SHORT


@dataclass(frozen=True)
class _Window:
    """Changes allowed at a pin, in ps relative to its original arrivals."""

    hold: float
    setup: float
    clear: float

    def merge(self, other):
        """One input of a shared gate must meet every downstream requirement."""
        return _Window(max(self.hold, other.hold), min(self.setup, other.setup),
                       min(self.clear, other.clear))


def _windows(plan, period):
    """Reserve the existing setup and clear deadlines and tighten hold.

    A later bank needs time for the preceding FAST recovery. Its hold
    limit also depends on when the preceding word clears D.
    """
    result = {}
    recovery = 0
    stages = plan["stages"]
    for i, stage in enumerate(stages):
        limits = {row["name"]: pulse_schedule._limits(
            row, stage, i == 0, i == len(stages) - 1, plan["eval_width_ps"], plan["guard_ps"])
            for row in stage["relays"]}
        setup = max(row["setup"] for row in limits.values())
        clear = max(row.get("clear", -inf) for row in limits.values())
        if not i:
            setup = max(setup, stage["advance_ps"])
        hold = period - max(setup + recovery, clear)
        for name, row in limits.items():
            result[name] = _Window(row["hold"] - hold, setup - row["setup"],
                                   clear - row["clear"] if i else inf)
        recovery = stage["recovery_ps"]
    return result


def _pin_bounds(lib, kind, pin, arrival, load):
    """Estimate one pin's contribution to the first and last output edges."""
    early, late = inf, -inf
    for edge, key in enumerate(("fall_slew_ps", "rise_slew_ps")):
        slew = arrival[key]
        for output in (0, 1):
            if (kind, pin, edge, output) in lib.arcs:
                delay, transition = lib.delay(kind, pin, edge, output, slew, load)
                # Arrival bounds include the valid rail on either side of
                # the 50% crossing. Replace the input slew with the output's.
                delta = .65 * (transition - slew)
                early = min(early, delay - delta)
                late = max(late, delay + delta)
    return (arrival["first_ps"] + early, arrival["settled_ps"] + late,
            arrival["reset_first_ps"] + early, arrival["reset_settled_ps"] + late)


def _gate_windows(cell, window, arcs):
    """Pass only the unmet part of a hold deficit up each input branch."""
    reset = cell["stage"] > 0
    first = min(row[2 if reset else 0] for row in arcs.values())
    setup = max(row[1] for row in arcs.values())
    clear = max(row[3] for row in arcs.values())
    for pin, row in arcs.items():
        yield pin, _Window(window.hold + first - row[2 if reset else 0],
                           window.setup + setup - row[1], window.clear + clear - row[3])


def _chain(need, slack, steps, areas, budget):
    """Use long cells for distance and short cells for the remaining slack."""
    if need <= 0 or slack <= 0:
        return ()
    best = (need, 0, 0)
    chain = ()
    long, short = steps[LONG], steps[SHORT]
    for count in range(min(floor(slack / long), floor(budget / areas[LONG])) + 1):
        remaining = need - count * long
        available = min(floor((slack - count * long) / short),
                        floor((budget - count * areas[LONG]) / areas[SHORT]))
        for extra in (floor(remaining / short), floor(remaining / short) + 1):
            extra = max(0, min(available, extra))
            delay = count * long + extra * short
            rank = (max(0, need - delay), count * areas[LONG] + extra * areas[SHORT], delay)
            if rank < best:
                best = rank
                chain = (LONG,) * count + (SHORT,) * extra
        if remaining <= 0:
            break
    return chain


def _branches(design, windows, paths, requested, endpoints_only):
    """Work on the worst bank first and collect all fanout constraints at a gate."""
    relays, gates = defaultdict(list), defaultdict(list)
    for cell in design["cells"]:
        if cell["type"] == mapper.RELAY:
            relays[cell["stage"]].append(cell)
        elif cell["name"] in paths:
            gates[cell["stage"]].append(cell)
    for stage in relays:
        relays[stage].sort(key=lambda c: -windows[c["name"]].hold)
    for stage in sorted(relays, key=lambda i: -windows[relays[i][0]["name"]].hold):
        for cell in relays[stage]:
            yield cell, "D", windows[cell["name"]]
        if endpoints_only:
            continue
        for cell in reversed(gates[stage]):
            net = cell["pins"][mapper.output_pin(cell["type"])]
            for pin, window in _gate_windows(cell, requested[net], paths[cell["name"]]):
                yield cell, pin, window


def _pad(design, windows, paths, steps, areas, budget, endpoints_only):
    """Walk backwards from D. Keep a branch delay local to its load pin."""
    requested = {}
    edits = []
    for cell, pin, window in _branches(design, windows, paths, requested, endpoints_only):
        name, net = cell["name"], cell["pins"][pin]
        chain = _chain(window.hold, min(window.setup, window.clear),
                       steps[name, pin], areas, budget)
        shift = 0
        for delay in chain:
            edits.append(dict(sink=f"{name}/{pin}", count=1, cell=delay))
            shift += steps[name, pin][delay]
            budget = max(0, budget - areas[delay])
        left = _Window(window.hold - shift, window.setup - shift, window.clear - shift)
        requested[net] = requested[net].merge(left) if net in requested else left
    return edits, requested


def _model(design, timing):
    """Evaluate loaded arcs once for all period and area targets."""
    lib, arrivals, loads = timing.lib, timing.arrivals, timing.loads
    paths, steps = {}, {}
    for cell in design["cells"]:
        name, kind, pins = cell["name"], cell["type"], cell["pins"]
        out = mapper.output_pin(kind)
        if kind == mapper.RELAY:
            inputs = ["D"]
        elif pins[out] in arrivals:
            inputs = [pin for pin in pins if pin != out]
            paths[name] = {pin: _pin_bounds(lib, kind, pin, arrivals[pins[pin]], loads[pins[out]])
                           for pin in inputs}
        else:
            continue
        for pin in inputs:
            source = arrivals[pins[pin]]
            # Budget one load on the new wire. Re-estimation accounts for
            # the actual fanout and slew through every added cell.
            cap = lib.caps[kind, pin]
            steps[name, pin] = {
                delay: min(lib.delay(delay, "A", edge, edge, source[key], cap)[0]
                           for edge, key in enumerate(("fall_slew_ps", "rise_slew_ps")))
                for delay in (LONG, SHORT)}
    return paths, steps


def _sizes(design, timing, paths, requested, budget):
    """Spend area on loaded gates near an active setup or reset deadline."""
    lib, arrivals, loads = timing.lib, timing.arrivals, timing.loads
    gates = {}
    names = {}
    slack = {}
    for cell in design["cells"]:
        name, kind, pins = cell["name"], cell["type"], cell["pins"]
        if name not in paths:
            continue
        net = pins[mapper.output_pin(kind)]
        gates[net] = kind, {pin: pins[pin] for pin in paths[name]}
        names[net] = name
        slack[net] = min(requested[net].setup, requested[net].clear)
    selected = {}
    for adjusted, net, (drive, _) in generic_structural.sizing_moves(gates, lib, arrivals, loads, slack):
        if adjusted >= 0:
            break
        area = lib.area[drive] - lib.area[gates[net][0]]
        if names[net] not in selected and area <= budget:
            selected[names[net]] = drive
            budget -= area
    return selected


def _apply(design, edits, resized):
    result = deepcopy(design)
    for cell in result["cells"]:
        if cell["name"] in resized:
            cell["type"] = resized[cell["name"]]
    # Physical feedback can start from a mapping that already has pads.
    used = {c["name"] for c in design["cells"]}
    used.update(net for c in design["cells"] for net in c["pins"].values())
    ids = (int(match[1]) for name in used if (match := re.match(r"gdelay_(\d+)_", name)))
    first = max(ids, default=-1) + 1
    balance.insert(result, edits, first_id=first)
    if "sha256" in result:
        result["sha256"].pop("mapped.v", None)
    return result


def _quiet_period(design, arrivals, guard):
    """Reserve time for each delay cell to settle before the next wave at A."""
    pending = 0
    for cell in design["cells"]:
        if cell["type"] not in mapper.DELAYS:
            continue
        source, output = (arrivals[cell["pins"][pin]] for pin in ("A", "X"))
        pending = max(pending, output["settled_ps"] - source["first_ps"],
                      output["reset_settled_ps"] - source["reset_first_ps"])
    return pending + guard


def variants(design, *, limit=8, liberty=None, area_limit=None, bounds=None, rc=None):
    """Yield distinct data edits under a total cell area limit in µm².

    The input is a topologically ordered pulse mapping. Use paired relay
    bounds and extracted RC for routed feedback. New candidates need fresh
    timing because a pad or drive change also affects its driver's other loads.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative variant limit")
    if area_limit is not None and (not isfinite(area_limit) or area_limit <= 0):
        raise ValueError("expected a finite positive cell area limit")
    if not limit:
        return
    lib = generic_cost.library(liberty)
    base = sum(lib.area[cell["type"]] for cell in design["cells"])
    budget = (area_limit - base if area_limit is not None else base * .25)
    if budget <= 0:
        return
    timing = generic_cost.measure(design, liberty=liberty, rc=rc)
    if bounds is not None:
        names = [[r["name"] for r in bank["relays"]] for bank in bounds]
        expected = [[r["name"] for r in bank["relays"]] for bank in timing.bounds]
        if names != expected:
            raise ValueError("expected one timing row per relay in each bank")
    try:
        plan = generic_schedule.choose(timing.bounds if bounds is None else bounds)
    except pulse_schedule.Infeasible:
        # Only a pulse tree edit can repair a pulse that is too narrow.
        return
    period = plan["min_period_ps"]
    floor_ps = max(stage["min_tail_ps"] + stage["recovery_ps"] for stage in plan["stages"])
    paths, steps = _model(design, timing)
    _, requests = _pad(design, _windows(plan, period), paths, steps, lib.area, 0, False)
    resized = _sizes(design, timing, paths, requests, min(budget, base * .05))
    choices = []
    seen = set()
    for fraction, endpoints in ((.25, False), (.5, False), (.5, True), (.8, False),
                                (1, False), (.8, True), (.25, True)):
        target = period - fraction * (period - floor_ps)
        edits, _ = _pad(design, _windows(plan, target), paths, steps, lib.area, budget, endpoints)
        if edits:
            label = "endpoint" if endpoints else "branch"
            choices.append((f"{label}_{round(target)}", edits, {}))
    if resized:
        choices.append(("size", [], resized))
        sized = _apply(design, [], resized)
        sized_timing = generic_cost.measure(sized, liberty=liberty)
        sized_plan = generic_schedule.choose(sized_timing.bounds)
        sized_paths, sized_steps = _model(sized, sized_timing)
        remaining = budget - sum(lib.area[c["type"]] - lib.area[p["type"]]
                                 for c, p in zip(sized["cells"], design["cells"], strict=True))
        for fraction in (.5, .8):
            target = sized_plan["min_period_ps"] - fraction * (period - floor_ps)
            edits, _ = _pad(sized, _windows(sized_plan, target), sized_paths, sized_steps,
                            lib.area, remaining, False)
            if edits:
                choices.append((f"size_branch_{round(target)}", edits, resized))
    ranked = []
    for label, edits, changes in choices:
        key = tuple((e["sink"], e["cell"]) for e in edits), tuple(changes.items())
        if key in seen:
            continue
        seen.add(key)
        child = _apply(design, edits, changes)
        updated = generic_cost.measure(child, liberty=liberty)
        try:
            candidate = generic_schedule.choose(updated.bounds)
        except pulse_schedule.Infeasible:
            continue
        period = candidate["min_period_ps"]
        if _quiet_period(child, updated.arrivals, candidate["guard_ps"]) > period:
            continue
        area = sum(lib.area[cell["type"]] for cell in child["cells"])
        ranked.append((period * area, label, child))
    for _, label, child in sorted(ranked, key=lambda item: item[:2])[:limit]:
        yield label, child
