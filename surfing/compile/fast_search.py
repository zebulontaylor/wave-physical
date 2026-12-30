"""Choose FAST sinks at a fixed launch rate and check the same circuit on fresh data."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
import fcntl
import json
from pathlib import Path
import re

from surfing.compile_energy.intervals import record
from surfing.extracted.run import simulate, stage
from surfing.sweep import BUILD

from . import area, check, emit, fast, fast_select
from .fast_compact import compact


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def write_gate_map(graph, out):
    """Write the selected FAST decisions in source gate order from a saved search."""
    selected = json.loads((out/"graph.json").read_text())
    plan = json.loads((out/"plan.json").read_text())
    if plan["source_graph_sha256"] != emit.graph_hash(graph):
        raise ValueError("FAST plan belongs to a different source graph")
    selection = fast.load(out/"plan.json", selected)
    removed = set(plan["removed_original_relays"])
    if len(removed) != len(plan["removed_original_relays"]):
        raise ValueError("duplicate removed relay IDs")
    rows = []
    physical = iter(selected["nodes"])
    for node in graph["nodes"]:
        i, op, level = node["id"], node["op"], node["level"]
        if i in removed:
            if op != "sbuf":
                raise ValueError(f"cannot bypass non-relay gate {i}")
            removed.remove(i)
            rows.append([i, "", op, level, "bypassed", "replace relay with a direct wire"])
            continue
        gate = next(physical, None)
        if gate is None or (gate["op"], gate["level"]) != (op, level):
            raise ValueError(f"physical gate mismatch at original gate {i}")
        j = gate["id"]
        decision = plan["decisions"][str(j)]
        if (decision["op"], decision["level"], decision["assist"]) != (op, level, selection[j]):
            raise ValueError(f"FAST decision mismatch at physical gate {j}")
        rows.append([i, j, op, level, selection[j], decision["reason"]])
    if removed or next(physical, None) is not None:
        raise ValueError("gate map does not cover the selected graph")
    path = out/"gate_map.csv"
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["original_id", "physical_id", "op", "level", "fast_mode", "reason"])
        writer.writerows(rows)
    return path


@dataclass
class Candidate:
    graph: dict
    removed: list
    profile: str
    protected: tuple
    selection: dict
    inventory: dict
    restored: tuple = ()

    def plan(self):
        decisions = fast_select.explain(self.graph, self.profile, protect=self.protected, restore=self.restored)
        return dict(graph_sha256=emit.graph_hash(self.graph), profile=self.profile,
                    removed_original_relays=self.removed, protected_gates=self.protected,
                    restored_gates=self.restored, selection=self.selection, decisions=decisions)

    def rank(self):
        # At a fixed launch period, a smaller footprint gives more results per area.
        return self.inventory["cell_area_um2"], -Counter(self.selection.values())["off"]


def propose(graph, profiles, bypass):
    variants = [(graph, [])]
    if bypass:
        variants.extend(compact(graph, mode) for mode in ("all", "chains"))
    for g, removed in variants:
        for profile in profiles:
            yield candidate(g, removed, profile)


def candidate(g, removed, profile, protect=(), restore=()):
    selection = fast_select.select(g, profile, protect=protect, restore=restore)
    return Candidate(g, removed, profile, protect, selection, area.inventory(g, selection=selection), restore)


def nearest_static(trial, gate):
    """Find the nearest static drivers that can lengthen a short pulse."""
    inputs = {n["id"]: n["args"] for n in trial.graph["nodes"]}
    frontier, seen = {gate}, set()
    while frontier:
        found = {i for i in frontier if trial.selection.get(i) == "off"}
        if found:
            return found
        seen.update(frontier)
        frontier = {j for i in frontier for j in inputs.get(i, ())} - seen
    return set()


def repair(trial, result):
    """Restore timed recharge upstream of the first observed fault in each class."""
    marked = set(trial.protected)
    restored = set(trial.restored)
    ids = trial.selection.keys()
    for witness in result["first"].values():
        match = re.fullmatch(r"(?:[tnf]|pin_xg)(\d+)(?:_[abc][tf])?", witness["pin"])
        if match and int(match[1]) in ids:
            gate = int(match[1])
            if witness.get("reason") == "runt":
                restored.update(nearest_static(trial, gate))
            else:
                marked.add(gate)
    if marked == set(trial.protected) and restored == set(trial.restored):
        return None
    new = candidate(trial.graph, trial.removed, trial.profile, tuple(sorted(marked)), tuple(sorted(restored)))
    return new if new.selection != trial.selection else None


def run_burst(trial, rows, folder, period, read=None, *, placement=None):
    d = emit.layout(emit.design(trial.graph, rows, period=period, selection=trial.selection),
                    placement=placement)
    return simulate_deck(d, folder, read)


def simulate_deck(d, folder, read):
    """Simulate one bound circuit under the shared SPICE lock and audit its samples."""
    BUILD.mkdir(parents=True, exist_ok=True)
    with (BUILD/"spice.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stage(d, folder)
        save(folder/"meta.json", emit.metadata(d))
        simulate(folder)
    diagnostics = {}
    result = check.measure(d, folder, read, diagnostics)
    save(folder/"meta.json", dict(emit.metadata(d), samples=result["samples"],
                                 samples_sha256=result["samples_sha256"]))
    save(folder/"results.json", result)
    save(folder/"diagnostics.json", dict(diagnostics, samples_sha256=result["samples_sha256"]))
    if result["verdict"] == "pass":
        save(folder/"intervals.json", record(folder))
    return result


def metrics(result, inventory, occupied=None, core_um2=None):
    """Report one completed dot or block result per launch for a passing burst."""
    if result["verdict"] != "pass" or result["errors"]:
        raise ValueError("cannot quote throughput or power for a failed burst")
    if result["cells"] != inventory["counts"] or result["graph_sha256"] != inventory["graph_sha256"]:
        raise ValueError("simulated cells differ from the counted circuit")
    period = result["source"]["period_ps"]
    area_um2 = inventory["cell_area_um2"]
    count = len(result["expected"])
    return dict(launches=count, period_ps=period, read_ps=result["read_ps"],
                read_margin_ps=result["q"]["margin_ps"], cell_area_um2=area_um2,
                million_results_s=round(1e6/period, 6),
                gresults_s_mm2_cell=round(1e9/(period*area_um2), 6),
                placed_core_area_um2=core_um2,
                gresults_s_mm2_placed=round(1e9/(period*core_um2), 6) if core_um2 else None,
                burst_pj_per_result=round(result["energy_pj"]/count, 6),
                occupied_mw=None if occupied is None else round(1000*occupied/period, 6))


def train(candidates, rows, out, period, max_trials, runner=run_burst):
    """Compare all candidates that can still beat the best passing area."""
    pool = list(candidates)
    attempts, seen = [], set()
    best = None
    while pool and len(attempts) < max_trials:
        pool.sort(key=Candidate.rank, reverse=True)
        trial = pool.pop()
        area_um2 = trial.inventory["cell_area_um2"]
        if best and area_um2 > best[0][0]:
            break
        key = (emit.graph_hash(trial.graph), tuple(sorted(trial.selection.items())))
        if key in seen:
            continue
        seen.add(key)
        name = f"trial_{len(attempts)}"
        result = runner(trial, rows, out/name, period)
        passed = result["verdict"] == "pass" and not result["errors"]
        summary = dict(name=name, profile=trial.profile, removed=len(trial.removed),
                       protected=trial.protected, restored=trial.restored, modes=Counter(trial.selection.values()),
                       cell_area_um2=area_um2, verdict=result["verdict"], errors=result["errors"],
                       faults={k: v["pin"] for k, v in result["first"].items()},
                       energy_pj=result["energy_pj"], read_ps=result["read_ps"],
                       samples_sha256=result["samples_sha256"])
        attempts.append(summary)
        print(name, trial.profile, summary["modes"], area_um2, result["verdict"], flush=True)
        if passed:
            score = (area_um2, result["energy_pj"])
            if best is None or score < best[0]:
                best = score, trial, result, name
        else:
            fixed = repair(trial, result)
            if fixed:
                pool.append(fixed)
        save(out/"trials.json", attempts)
    return best


def search(graph, training, tests, out, *, period=720, profiles=fast_select.PROFILES,
           bypass=False, max_trials=8, placement_rc=False):
    if max_trials < 1 or not profiles or not tests:
        raise ValueError("need candidates, a positive trial budget and a holdout")
    words = {w for w, _ in training}
    for rows in tests:
        if words.intersection(w for w, _ in rows):
            raise ValueError("training and test bursts must use disjoint inputs")
        words.update(w for w, _ in rows)
    out.mkdir(parents=True)
    if placement_rc:
        (out/"train.hex").write_text("".join(f"{x:x} {y:x}\n" for x, y in training))

    def run_trial(trial, rows, folder, period):
        placement = None
        if placement_rc:
            from surfing import fast_route
            lower = folder.with_suffix(".json")
            save(lower, trial.graph)
            placement = out/(folder.name+"_place")
            fast_route.prepare(placement, lower, out/"train.hex", selection=trial.selection)
        return run_burst(trial, rows, folder, period, placement=placement)

    best = train(propose(graph, profiles, bypass), training, out, period, max_trials, run_trial)
    if not best:
        return False
    _, trial, trained, name = best
    placement = out/(name+"_place") if placement_rc else None
    core = None
    if placement:
        core = json.loads((placement/"preflight.json").read_text())["placed_core_area_um2"]
    save(out/"graph.json", trial.graph)
    save(out/"area.json", trial.inventory)
    save(out/"plan.json", dict(trial.plan(), source_graph_sha256=emit.graph_hash(graph),
                               selected=name, period_ps=period, read_ps=trained["read_ps"],
                               training_samples_sha256=trained["samples_sha256"],
                               annotation=trained["annotation"], includes_sha256=trained["includes_sha256"]))
    write_gate_map(graph, out)
    # No failed holdout can change the physical plan or the read selected above.
    results = []
    for i, rows in enumerate(tests):
        folder = out/("holdout" if i == 0 else f"extra_{i}")
        r = run_burst(trial, rows, folder, period, trained["read_ps"], placement=placement)
        if any(r[k] != trained[k] for k in ("includes_sha256", "annotation")):
            raise ValueError("changed device models or wires after training")
        if r["verdict"] != "pass" or r["errors"]:
            print("Rejected", folder, r["errors"])
            return False
        occupied = json.loads((folder/"intervals.json").read_text())["occupied_pj"]
        results.append(metrics(r, trial.inventory, occupied, core))
    save(out/"summary.json", dict(selected=name, tests=results))
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("train", type=Path)
    p.add_argument("holdout", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--extra-test", type=Path, action="append", default=[])
    p.add_argument("--period", type=int, default=720, help="TT launch period in ps")
    p.add_argument("--profiles", choices=fast_select.PROFILES, nargs="+", default=fast_select.PROFILES)
    p.add_argument("--compact", action="store_true", help="also consider removing private relays")
    p.add_argument("--placement-rc", action="store_true",
                   help="place each candidate and simulate with estimated per-sink wire RC")
    p.add_argument("--max-trials", type=int, default=8)
    a = p.parse_args()
    ok = search(json.loads(a.graph.read_text()), emit.vectors(a.train),
                [emit.vectors(path) for path in [a.holdout, *a.extra_test]], a.out,
                period=a.period, profiles=a.profiles, bypass=a.compact, max_trials=a.max_trials,
                placement_rc=a.placement_rc)
    print(a.out/("summary.json" if ok else "trials.json"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
