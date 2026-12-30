"""Select common arithmetic drive strengths for the four replicas."""

import argparse
from collections import defaultdict
from graphlib import TopologicalSorter
import json
from pathlib import Path

import numpy as np

from extract import PREFIX, ROOT, TOP, TRIALS, TT, arcs, digest, read, run
from balance.physical import load
from balance.pareto.snapshot import strip
from balance.pareto.optimize import CELLS, LOADED
from balance.pareto.local import EXTRA, STEADY

WORK = ROOT / "build/pareto/sizing"
EDGES = {"^": "rise", "v": "fall"}
COPIES = {"d00", "d01", "d10", "d11"}


def seed(tag):
    base = TRIALS / tag
    route = base / "route" / TOP
    trial = read(route / "trial.json")
    models, _, _ = load(base, TOP)
    plan = read(base / TOP / "plan.json")
    if trial["launch_clock_stages"] or plan["top"] != TOP:
        raise ValueError("expected the unskewed compact tile")
    return models[TT], plan, trial, arcs(run(route, trial, {}))


def replicated(candidates):
    """Check the four copies have identical arithmetic and drive choices."""
    choices = defaultdict(dict)
    for name, entry in candidates.items():
        choices[name[3:]][name[:3]] = entry["resize"]
    if not choices or any(row.keys() != COPIES or len(set(row.values())) != 1
                          for row in choices.values()):
        raise ValueError("incomplete or mismatched dot replicas")
    return {k: v["d00"] for k, v in choices.items()}


def remove_delay_arcs(candidates):
    # The new delay plan reuses instance indices for different branches.
    for entry in candidates.values():
        entry["changes"] = [row for row in entry["changes"]
                            if not row[0].startswith("wp_delay_")
                            and not row[1].startswith("wp_delay_")]


def proposal(model, seed_plan, plan, calibrated=False):
    if plan == seed_plan:
        return model
    if (plan["top"] != TOP or plan["mapped_sha256"] != seed_plan["mapped_sha256"]
            or [e for e in plan["edits"] if "resize" in e]
            != [e for e in seed_plan["edits"] if "resize" in e]):
        raise ValueError("proposal changes the original tile")
    bare = strip(model, seed_plan)
    edits, seen = [], set()
    for e in plan["edits"]:
        if "resize" in e:
            continue
        if "also" in e or e["count"] < 1:
            raise ValueError("expected positive, single-sink delay edits")
        idx = CELLS.index(e["cell"].removeprefix(PREFIX))
        rise, fall = (STEADY if calibrated else LOADED)[idx]
        count = e["count"]
        if calibrated and e["sink"] not in seen:
            seen.add(e["sink"])
            dr, df = EXTRA[idx]
            edits.append((e["sink"], 1, dict(rise=rise + dr, fall=fall + df)))
            count -= 1
        if count:
            edits.append((e["sink"], count, dict(rise=rise, fall=fall)))
    return bare.edited(edits)


def scenarios(model, candidates):
    """Derive one response column per distinct gate in a dot copy."""
    groups = sorted({name[3:] for name in candidates})
    ix = {name: i + 1 for i, name in enumerate(groups)}
    changes = defaultdict(lambda: np.zeros((2, len(groups) + 1)))
    for name, data in candidates.items():
        for src, dst, kind, f, t, lo, hi in data["changes"]:
            if kind == "Reg Clk to Q":
                key = (dst, EDGES[t])
            elif kind == "wire":
                key = (src, dst, EDGES[f])
            else:
                key = (src, dst, EDGES[f], EDGES[t])
            changes[key][:, ix[name[3:]]] += lo, hi
    launch = {v: changes[v] + np.array(times)[:, None] for v, times in model.launch.items()}
    inputs = {}
    order = TopologicalSorter({v: {a.source for a in arcs} for v, arcs in model.inputs.items()})
    for v in order.static_order():
        if v in launch:
            continue
        inputs[v] = []
        for a in model.inputs[v]:
            src, f = a.source
            effect = changes[src, a.sink, f] + changes[a.sink, v[0], f, v[1]]
            inputs[v].append((a.source, a.sink, effect + np.array([a.early, a.late])[:, None]))
    return groups, launch, inputs


def bounds(model, launch, inputs):
    times = dict(launch)
    pulses = defaultdict(list)
    for v, paths in inputs.items():
        early, late = [], []
        for source, sink, delays in paths:
            early.append(times[source][0] + delays[0])
            late.append(times[source][1] + delays[1])
            if v in model.endpoints:
                continue
            pin, edge = source
            if sink.startswith("wp_delay_"):
                opposite = "fall" if edge == "rise" else "rise"
                pulses[sink].append(late[-1] - times[pin, opposite][0])
            else:
                spread = (np.maximum(times[pin, "rise"][1], times[pin, "fall"][1])
                          - np.minimum(times[pin, "rise"][0], times[pin, "fall"][0]))
                pulses[sink].append(spread + delays[1])
        times[v] = np.stack([np.minimum.reduce(early), np.maximum.reduce(late)])
    upper, lower = [], []
    for v, (latency, setup, hold) in sorted(model.endpoints.items()):
        upper.append(times[v][1] - latency + setup + model.uncertainty)
        lower.append(times[v][0] - latency - hold - model.uncertainty)
    quiet = np.stack([np.maximum.reduce(p) for p in pulses.values()]) + model.uncertainty
    return np.stack(upper), np.stack(lower), quiet


def optimize(models, cycles, period, limit=30, spread=False):
    views = []
    expected = replicated(models[0][1])
    for model, candidates in models:
        if replicated(candidates) != expected:
            raise ValueError("different sizing candidates across models")
        groups, launch, inputs = scenarios(model, candidates)
        views.append((model, launch, inputs))
    selected = []
    for step in range(limit + 1):
        setup, hold, pulse = [np.vstack(rows) for rows in zip(*(bounds(*v) for v in views))]
        if spread:
            # Reserve a common interval for both polarities at each receiver.
            error = np.vstack([np.maximum(setup[::2], setup[1::2]) -
                               np.minimum(hold[::2], hold[1::2]), pulse])
        else:
            error = np.vstack([setup - cycles * period, (cycles - 1) * period - hold, pulse - period])
        # Smooth worst-case error so mirrored paths on other copies are not ignored.
        peak = error.max(axis=0)
        scale = 55 if spread else 30
        cost = peak + scale * np.log(np.exp((error - peak) / scale).sum(axis=0))
        cost[selected] = np.inf
        j = cost.argmin()
        print(step, "min", round(setup[:, 0].max() / cycles, 1), "max",
              round(hold[:, 0].min() / (cycles - 1), 1), "pulse", round(pulse[:, 0].max(), 1),
              "cost", round(cost[0], 2), "next", groups[j - 1] if j else "-", flush=True)
        if not j or cost[0] - cost[j] < (0.08 if spread else 0.5) or step == limit:
            break
        selected.append(j)
        for model, launch, inputs in views:
            for mat in list(launch.values()) + [d for paths in inputs.values() for _, _, d in paths]:
                mat += (mat[:, j] - mat[:, 0])[:, None]
    return [groups[j - 1] for j in selected]


def combined(tag, trial, baseline, candidates, selected):
    """Use a fresh STA process so all changed pin capacitances interact."""
    swaps = {}
    for name, spec in candidates.items():
        if name[3:] in selected:
            new = spec["resize"]
            swaps[name] = (new[:-1] + "1", new)
    route = TRIALS / tag / "route" / TOP
    probe = arcs(run(route, trial, swaps))
    if baseline.keys() != probe.keys():
        raise ValueError("changed arc inventory")
    result = []
    for key, old in baseline.items():
        result.append([*key, *(x - y for x, y in zip(probe[key], old))])
    return {"all": dict(changes=result)}


def report(model, changes, cycles):
    _, launch, inputs = scenarios(model, changes)
    setup, hold, pulse = bounds(model, launch, inputs)
    return [dict(lower_ps=float(np.max(s) / cycles), upper_ps=float(np.min(h) / (cycles - 1)),
                 pulse_ps=float(np.max(p)), spread_ps=float(np.max(s - h)))
            for s, h, p in zip(setup.T, hold.T, pulse.T)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tags", nargs="+")
    parser.add_argument("--calibrated", action="store_true")
    parser.add_argument("--spread", action="store_true")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--cycles", type=int, default=4)
    parser.add_argument("--period", type=int, default=1450)
    parser.add_argument("--selected", nargs="+")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.cycles < 2 or args.period < 1:
        parser.error("expected at least two cycles and a positive period")
    models, inputs = [], []
    for tag in args.tags:
        raw, original, trial, baseline = seed(tag)
        proposed = read(args.plan) if args.plan else original
        g = proposal(raw, original, proposed, args.calibrated)
        table = read(WORK / f"{tag}_2.json")
        if (table["tag"] != tag or table["drive"] != 2
                or digest(TRIALS / tag / "route" / TOP / "trial.json") != table["seed_sha256"]):
            raise ValueError("stale sizing inputs")
        candidates = table["candidates"]
        if proposed != original:
            remove_delay_arcs(candidates)
        models.append((g, candidates))
        inputs.append((tag, trial, baseline, proposed != original))
    selected = args.selected or optimize(models, args.cycles, args.period,
                                         70 if args.spread else 30, args.spread)
    print(selected)
    for (g, candidates), (tag, trial, baseline, transfer) in zip(models, inputs):
        result = combined(tag, trial, baseline, candidates, selected)
        if transfer:
            remove_delay_arcs(result)
        print(tag, "combined fixed-SPEF estimate", report(g, result, args.cycles))
    if args.out:
        sizes = [dict(instance=n, resize=c["resize"]) for n, c in sorted(candidates.items())
                 if n[3:] in selected]
        if len(sizes) != 4 * len(selected):
            raise ValueError("unknown or repeated gate")
        args.out.write_text(json.dumps(dict(proposed, edits=proposed["edits"] + sizes), indent=2) + "\n")


if __name__ == "__main__":
    main()
