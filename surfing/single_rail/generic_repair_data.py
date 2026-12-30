"""Propose data delays from the measured training and fresh relay windows."""

from math import ceil, floor, inf, isfinite

from . import generic_balance as balance, generic_cost, map as mapper, window_fit


def _requirements(design, limits, target_ps):
    """Translate each measured interval into a hold deficit and setup budget.

    Setup and hold already include the guard. In later banks the previous
    FAST recovery consumes part of the launch interval. Keep the current
    latest setup deadline so that padding cannot move the whole bank later.
    """
    calibration = limits["calibration"]
    if (calibration["source"] not in ("fit1", "fit2", "fit3")
            or set(calibration["traces"]) != {"training", "fresh"}):
        raise ValueError("expected training and fresh windows from fit1, fit2 or fit3")
    mapped = design.get("sha256", {}).get("mapped.v")
    if mapped and calibration.get("route_sha256", {}).get("mapped.v") != mapped:
        raise ValueError("measured windows belong to a different mapping")
    stages = limits["stages"]
    if len(stages) != len(design["banks"]):
        raise ValueError("measured bank count differs from mapping")
    windows = {}
    recovery = 0
    earliest = 0
    for index, stage in enumerate(stages):
        relays = stage["relays"]
        names = {c["name"] for c in design["cells"]
                 if c["type"] == mapper.RELAY and c["stage"] == index}
        if not names or names != relays.keys():
            raise ValueError(f"expected every relay in bank {index}")
        if not all(isfinite(x) for pair in relays.values() for x in pair):
            raise ValueError(f"nonfinite window in bank {index}")
        # Match window_fit's nonnegative FAST phase and fit_banks' strictly
        # positive margin on each integer edge.
        lower = max(0, stage["advance_ps"] - earliest, max(x for x, _ in relays.values()))
        earliest += lower
        setup = ceil(lower + .001)
        for name, (left, hold) in relays.items():
            need = setup + ceil(hold + .001) + recovery - target_ps
            windows[name] = balance._Window(need, setup - left, inf)
        recovery = stage["recovery_ps"]
        if not isfinite(recovery) or recovery < 0:
            raise ValueError(f"invalid recovery in bank {index}")
    return windows


def _direct(design, windows, timing, steps, budget, limit):
    """Try a small buffer for a narrow gap and delay cells for longer paths."""
    lib = timing.lib
    relays = {c["name"]: c for c in design["cells"] if c["type"] == mapper.RELAY}
    small, mixed = [], []
    buffer_budget = mixed_budget = budget
    for name, window in sorted(windows.items(), key=lambda item: -item[1].hold):
        if window.hold <= 0 or window.setup <= 0:
            continue
        source = timing.arrivals[relays[name]["pins"]["D"]]
        cap = lib.caps[mapper.RELAY, "D"]
        step = max(lib.delay(mapper.BUFFER, "A", edge, edge, source[key], cap)[0]
                   for edge, key in enumerate(("fall_slew_ps", "rise_slew_ps")))
        area = lib.area[mapper.BUFFER]
        required = min(ceil(window.hold / step), floor(window.setup / step))
        count = min(required, floor(buffer_budget / area))
        if count:
            small.append(dict(sink=f"{name}/D", cell=mapper.BUFFER, count=count))
            buffer_budget -= count * area
        chain = balance._chain(window.hold, window.setup, steps[name, "D"], lib.area, mixed_budget)
        # Keep the short buffer on pins that cannot fit a delay cell.
        if chain:
            mixed.extend(dict(sink=f"{name}/D", cell=kind, count=1) for kind in chain)
            mixed_budget -= sum(lib.area[kind] for kind in chain)
        else:
            count = min(required, floor(mixed_budget / area))
            if count:
                mixed.append(dict(sink=f"{name}/D", cell=mapper.BUFFER, count=count))
                mixed_budget -= count * area
    yield "buffer", small
    yield "mixed", mixed
    if len(small) > 1:
        # A single endpoint may suffice when loading changes a shared path.
        for edit in small[:limit]:
            yield "buffer_" + edit["sink"].split("/")[0], [edit]


def _project(design, edits, *, liberty, rc, limits, timing):
    """Re-evaluate all siblings and project the measured windows on the new loads."""
    child = balance._apply(design, edits, {})
    old = {c["name"]: c for c in design["cells"]}
    changed = set()
    for edit in edits:
        name, pin = edit["sink"].split("/")
        changed.add(old[name]["pins"][pin])
    # An edited load changes its original wire. Retain extracted RC on
    # untouched wires and estimate the changed and newly created branches.
    retained = None if rc is None else {n: row for n, row in rc.items() if n not in changed}
    new = generic_cost._Timing(child, liberty, retained, partial_rc=True)
    try:
        projected = window_fit.project(limits, new.bounds, reference=timing.bounds)
    except ValueError:
        return None
    for before, after in zip(limits["stages"], projected["stages"], strict=True):
        for side in (0, 1):
            deadline = max(row[side] for row in before["relays"].values())
            if any(row[side] > deadline for row in after["relays"].values()):
                return None
    period = projected["min_period_ps"]
    if period >= limits["min_period_ps"]:
        return None
    # Total switched capacitance is a proxy for added energy. The new
    # physical candidate still needs measured energy and a fresh trace.
    extra_load = sum(new.loads.values()) - sum(timing.loads.values())
    return child, period, extra_load


def variants(design, *, liberty, rc, limits, target_ps, limit=8, area_limit=None):
    """Yield distinct (label, mapping) pairs under an optional total area cap in µm².

    Use a measured window_fit plan from both calibration bursts. A proposal
    can narrow an infeasible window without reaching the target on its own.
    The caller can combine it with pulse-tree edits before rerouting.
    """
    if type(target_ps) is not int or target_ps <= 0:
        raise ValueError("expected a positive integer target in ps")
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative variant limit")
    if area_limit is not None and (not isfinite(area_limit) or area_limit <= 0):
        raise ValueError("expected a positive finite area limit")
    if not limit:
        return
    windows = _requirements(design, limits, target_ps)
    if not any(w.hold > 0 for w in windows.values()):
        return
    timing = generic_cost.measure(design, liberty=liberty, rc=rc)
    areas = timing.lib.area
    base = sum(areas[cell["type"]] for cell in design["cells"])
    budget = area_limit - base if area_limit is not None else base * .25
    if budget <= 0:
        return
    paths, steps = balance._model(design, timing)
    proposals = list(_direct(design, windows, timing, steps, budget, limit))
    # A D pad can be too large when the same relay also has a late path.
    # In that case the shorter branch can have room before reconvergence.
    branch, _ = balance._pad(design, windows, paths, steps, areas, budget, False)
    proposals.append(("branch", branch))
    seen, ranked = set(), []
    for label, edits in proposals:
        key = tuple((e["sink"], e["cell"], e["count"]) for e in edits)
        area = sum(areas[e["cell"]] * e["count"] for e in edits)
        if not edits or key in seen or area > budget + 1e-9:
            continue
        seen.add(key)
        result = _project(design, edits, liberty=liberty, rc=rc, limits=limits, timing=timing)
        if result is None:
            continue
        child, period, load = result
        score = (max(0, period - target_ps), area, load, period)
        ranked.append((score, label, child))
    for _, label, child in sorted(ranked, key=lambda item: item[:2])[:limit]:
        yield "data_" + label, child
