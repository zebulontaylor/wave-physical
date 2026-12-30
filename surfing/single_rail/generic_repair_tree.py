"""Repair pulse grouping from the measured data windows of a routed kernel."""

from math import isfinite

from . import generic_cost, generic_proof, generic_repair_windows, generic_tree
from . import map as mapper, pulse_schedule, window_fit
from .generic_physical import _connections


def _splits(stage, reference, step, limit):
    """Try one more E buffer on each suffix of the latest data paths.

    Undo the old E offsets first. Delaying a leaf by one step reduces
    setup by that step and increases hold by the same amount. For a fixed
    delay, moving an earlier sink cannot help until all later ones move.
    """
    windows = {}
    for row in reference["relays"]:
        name = row["name"]
        setup, hold = stage["relays"][name]
        windows[name] = (setup + row["eval_opening_ps"], hold - row["eval_closing_ps"])
    names = sorted(windows, key=lambda n: (windows[n][0], n))
    # Find the worst hold remaining on the early side for every split.
    early_hold = []
    worst = -float("inf")
    for name in names:
        worst = max(worst, windows[name][1])
        early_hold.append(worst)
    choices = []
    late_hold = -float("inf")
    for i in range(len(names) - 1, 0, -1):
        late_hold = max(late_hold, windows[names[i]][1])
        setup = max(windows[names[i - 1]][0], windows[names[-1]][0] - step)
        hold = max(early_hold[i - 1], late_hold + step)
        choices.append((setup + hold, i))
    for _, i in sorted(choices)[:limit]:
        yield names, set(names[i:])


def _edits(design, fitted, intervals, model, relays, limit):
    """Keep adequate banks intact unless their recovery limits the target."""
    capacity, step = generic_tree._capacity(model.lib)
    buffer_cap = model.lib.caps[mapper.BUFFER, "A"]
    for i, (stage, interval, ref) in enumerate(zip(
            fitted["stages"], intervals["banks"], model.bounds, strict=True)):
        e, fast = design["evaluates"][i], design["phases"][i]
        order, _, fanout, branch = generic_tree._profile(
            i, ref["relays"], relays, model.loads, capacity, buffer_cap)
        if interval["deficit_ps"] > 0:
            for names, delayed in _splits(stage, ref, step, limit):
                # Try parallel E leaves with a delayed branch. A matching
                # FAST delay can protect the tail but costs reset time.
                for size in sorted({fanout["E"], max(1, fanout["E"] * 3 // 4)}):
                    tree = generic_tree._tree(names, delayed, size, branch, False)
                    yield i, "skew", {e: tree}
                    paired = generic_tree._tree(order["FAST"], delayed, fanout["FAST"], branch, False)
                    yield i, "paired", {e: tree, fast: paired}
        if stage["recovery_ps"] + stage["min_tail_ps"] >= intervals["period_ps"] or (
                i + 1 < len(intervals["banks"]) and intervals["banks"][i + 1]["deficit_ps"]):
            # A shorter FAST path can free time for D in the next bank.
            yield i, "recovery", {
                fast: generic_tree._tree(order["FAST"], set(), fanout["FAST"], branch, False)}


def _replace(design, edits, roots):
    """Rebuild only edited trees so unchanged wires retain their pin identities."""
    clocks = set(edits)
    for cell in design["cells"]:
        if cell["type"] == mapper.BUFFER and cell["pins"]["A"] in clocks:
            clocks.add(cell["pins"]["X"])
    trees = {root: edits.get(root, ()) for root in roots}
    return generic_tree._build(design, clocks, trees)


def _rails(fitted, projected, before, after):
    """Check the predicted 90% plateaus and charge added loss against measured dwell."""
    guard = fitted["guard_ps"]
    sample = fitted["calibration"]["step_ps"]
    for i, (old, new) in enumerate(zip(before, after, strict=True)):
        prior = {r["name"]: r for r in old["relays"]}
        dwell = fitted["stages"][i]["measured_min_e_high_90_ps"]
        for row in new["relays"]:
            loss = pulse_schedule._rail_loss(row, "eval")
            extra = loss - pulse_schedule._rail_loss(prior[row["name"]], "eval")
            if (projected["eval_width_ps"] - loss < guard or dwell - max(0, extra) < sample
                    or projected["widths_ps"][i] - pulse_schedule._rail_loss(row, "fast") < guard):
                return False
    return True


def variants(design, *, liberty, fitted, target_ps, rc=None, limit=8):
    """Yield pulse edits in projected timing order, using only calibration windows.

    The fit must come from generic training and fresh inputs on
    this mapping. Recompute delays for the proposed connections and transfer
    the observed windows by the predicted differences. A new route and
    transient check are required before accepting a repair.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative pulse edit limit")
    if not limit:
        return
    source = fitted["calibration"]
    if source["source"] not in ("fit1", "fit2", "fit3") or set(source["traces"]) != {"training", "fresh"}:
        raise ValueError("expected fit1, fit2 or fit3 training and fresh windows")
    if source["route_sha256"]["mapped.v"] != design["sha256"]["mapped.v"]:
        raise ValueError("calibration does not match mapping")
    generic_proof.check(design)
    intervals = generic_repair_windows.intervals(design, fitted, period_ps=target_ps)
    if len(fitted["stages"]) != len(design["banks"]):
        raise ValueError("calibration bank count differs from mapping")
    if not all(isfinite(b["measured_min_e_high_90_ps"]) and b["measured_min_e_high_90_ps"] > 0
               for b in fitted["stages"]):
        raise ValueError("expected measured E high intervals")
    if target_ps >= fitted["min_period_ps"]:
        return
    relays, _, initial = generic_tree._parent(design)
    parent = generic_cost.measure(design, liberty=liberty, rc=rc)
    pins = _connections(design)
    seen = {tuple(generic_tree._key(tree) for tree in initial.values())}
    candidates = []

    def evaluate(label, edits):
        trees = {**initial, **edits}
        key = tuple(generic_tree._key(tree) for tree in trees.values())
        if key in seen:
            return
        seen.add(key)
        child = _replace(design, edits, initial)
        child_pins = _connections(child)
        wires = {net: value for net, value in (rc or {}).items() if pins[net] == child_pins.get(net)}
        bounds = generic_cost._Timing(child, liberty, wires, partial_rc=True).bounds
        try:
            projected = window_fit.project(fitted, bounds, reference=parent.bounds, lead_ps="auto")
        except ValueError:
            return
        if not _rails(fitted, projected, parent.bounds, bounds):
            return
        period = projected["min_period_ps"]
        rank = (period, len(child["cells"]), label)
        candidates.append((rank, child))
        return rank

    best = {}
    for stage, mode, edits in _edits(design, fitted, intervals, parent, relays, limit):
        rank = evaluate(f"tree_{mode}_{stage}", edits)
        if rank and (stage not in best or rank < best[stage][0]):
            best[stage] = rank, edits
    if len(best) > 1:
        joined = {root: tree for _, edits in best.values() for root, tree in edits.items()}
        evaluate("tree_joint", joined)
    winners = sorted(candidates, key=lambda row: row[0])
    for index, ((period, _, label), child) in enumerate(winners[:limit]):
        if period < fitted["min_period_ps"]:
            yield f"{label}_{index}", child
