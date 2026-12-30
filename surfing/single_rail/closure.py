"""Rerank routed single-rail dots and repair their tightest relay windows.

Run from wave-physical. Use --replay to audit saved routes and propose
edits without starting OpenROAD. Use --reuse to route only the new edits.
Each seed needs mapped.v, design.json, source.v and small.lib. Saved
seeds also need route/ with its original summary, SPEF and pin evidence.
Only proved layouts with audited routes and complete timing can win.
"""

import argparse
from copy import deepcopy
import json
from math import isfinite
import os
from pathlib import Path
import shutil
import subprocess
import sys

from . import evidence, map as mapper, moves, optimize as search, route
from ..wires.report import digest


REJECTIONS = (ValueError, KeyError, OSError, RuntimeError, subprocess.CalledProcessError)


def _read(path):
    return json.loads(path.read_text())


def _project(folder, row, schedule, *, trace=None, reference=None):
    """Keep projected margins separate from the candidate's static schedule."""
    from . import window_fit

    if trace is not None:
        fitted = window_fit.fit(trace, eval_width_ps=schedule["eval_width_ps"])
        calibration = fitted["calibration"]
        if calibration["route_sha256"] != row["route_sha256"] or calibration["corner"] != "tt":
            raise ValueError("expected TT feedback from this exact route")
    else:
        # Both schedules use the same proxy loads, slew and relay delays.
        fitted = window_fit.project(_read(reference / "trace_fit.json"), schedule["stages"],
                                    reference=_read(reference / "schedule.json")["stages"])
    if fitted["guard_ps"] != schedule["guard_ps"]:
        raise ValueError("trace and static data guards differ")
    if not 0 < fitted["min_period_ps"] <= fitted["period_ps"]:
        raise ValueError("invalid projected period")
    prefix = "" if row["wiring"] == "extracted" else "estimated_"
    fit_path = folder / (prefix + "trace_fit.json")
    route.write_json(fit_path, fitted)
    row["projected_period_ps"] = fitted["min_period_ps"]
    row[prefix + "trace_fit_sha256"] = digest(fit_path)
    feedback = deepcopy(schedule)
    feedback["method"] = "projected D setup and hold priorities with static pulse margins"
    starts, phases, widths = fitted["eval_ps"], fitted["phases_ps"], fitted["widths_ps"]
    for index, (stage, measured) in enumerate(zip(feedback["stages"], fitted["stages"], strict=True)):
        limits = measured["relays"]
        if set(limits) != {row["name"] for row in stage["relays"]}:
            raise ValueError(f"trace relay mismatch in bank {index}")
        delta = starts[index] - starts[index-1] if index else starts[0]
        tail = phases[index-1] + widths[index-1] - starts[index-1] if index else fitted["period_ps"]
        for row in stage["relays"]:
            setup, hold = limits[row["name"]]
            setup_slack, hold_slack = delta - setup, tail - delta - hold
            if any(not isfinite(value) or value < 0 for value in (setup_slack, hold_slack)):
                raise ValueError(f"invalid projected margin at {row['name']}")
            row["slack_ps"].update(setup=setup_slack, hold=hold_slack)
    route.write_json(folder / (prefix + "feedback.json"), feedback)
    return feedback


def _plans(folder, wave_place, wave_route, schedule):
    """Give each tightly timed data branch and its local pulse leaf more weight."""
    if not (wave_place or wave_route):
        return
    weights = {}
    for stage in schedule["stages"]:
        for row in stage["relays"]:
            slack = row["slack_ps"]
            margin = min(slack["setup"], slack["hold"], slack.get("clear", float("inf")))
            # One guard interval of spare time tapers the priority back to 1.
            weights[row["name"]] = round(1 + 3 * max(0, 1 - margin / schedule["guard_ps"]), 3)
    plan = dict(mapped_sha256=digest(folder / "mapped.v"), relay_weights=weights)
    if wave_route:
        route.write_json(folder / "wave_route.json", plan)
    if wave_place:
        plan.update(bounds=schedule["stages"])
        route.write_json(folder / "wave_place.json", plan)


def _route(folder, liberty, util, threads):
    # route.py owns the physical and SPICE locks, extraction and pin audit.
    command = [sys.executable, "-B", "-m", "surfing.single_rail.route", str(folder),
               "--util", str(util), "--threads", str(threads)]
    for hook in ("wave_place", "wave_route"):
        plan = folder / (hook + ".json")
        if plan.is_file():
            command.extend(["--" + hook.replace("_", "-"), str(plan)])
    with (folder / "router.log").open("w") as log:
        subprocess.run(command, cwd=route.ROOT, env=dict(os.environ, SKY130HD=str(liberty.parent)),
                       stdout=log, stderr=subprocess.STDOUT, check=True)


def _audit(folder, platform):
    """Bind the scored layout to the same platform, relay views and placement plan."""
    summary, _ = evidence.inventory(folder)
    if summary["platform_sha256"] != platform:
        raise ValueError("route used a different SKY130 platform")
    hashes = summary["sha256"]
    for name, view in (("fast.lef", route.PULSE.with_suffix(".lef")),
                       ("fast.lib", Path(route.__file__).with_suffix(".lib")),
                       ("pulse_relay.spice", route.PULSE.with_suffix(".spice"))):
        if hashes[name] != digest(view):
            raise ValueError(f"changed relay view {name}")
    for hook in ("wave_place", "wave_route"):
        plan = folder / (hook + ".json")
        if plan.exists() or hook in summary or plan.name in hashes:
            files = [plan.name, hook + "_report.json"]
            if (hook not in summary or
                    any(hashes.get(name) != digest(folder / "route" / name) for name in files) or
                    (plan.exists() and hashes[plan.name] != digest(plan))):
                raise ValueError(f"missing or changed {hook} evidence")
    return summary


def _reject(result, row, error):
    row["error"] = str(error)
    if isinstance(error, subprocess.CalledProcessError):
        row["returncode"] = error.returncode
    result["rejected"].append(row)


def _score(folder, liberty, settings, limits, *, extracted=False, placement=None):
    spef = folder / "route/design.spef" if extracted else None
    score = search.score(folder, liberty, spef=spef, placement=placement, **settings)
    schedule = _read(folder / "schedule.json")
    if (score["variant"] != folder.name or (score["wiring"] == "extracted") != extracted or
            score["mapped_sha256"] != digest(folder / "mapped.v") or
            score["spef_sha256"] != digest(spef or folder / "estimated.spef") or
            any(schedule[key] != value for key, value in settings.items() if key != "advance_ps") or
            score["min_period_ps"] != schedule["min_period_ps"] or
            any(not isfinite(score[name]) or score[name] <= 0
                for name in ("area_um2", "min_period_ps", "energy_proxy_ff"))):
        raise ValueError("invalid candidate score")
    for key, limit in limits.items():
        if limit is not None and score[key] > limit:
            raise ValueError(f"{key} above limit")
    return score, schedule


def optimize(sources, out, liberty, *, rounds=1, beam=2, moves_per_parent=8, route_budget=4,
             guard_ps=30, eval_width_ps=155, advance_ps=110, area_limit=None, energy_limit_ff=None,
             target_ps=1000, replay=False, reuse=False, util=0.47826086956521746, threads=4,
             trace=None, wave_place=True, wave_route=False, proposal_file=None):
    """Keep the best audited route and archive estimates, failures and parent edits.

    The route budget includes failed attempts. Replay scores saved seeds and
    prepares one generation of edits. Reuse starts with the same saved
    seeds but permits fresh routes for their children.
    """
    out, liberty = Path(out).resolve(), Path(liberty).resolve()
    sources = [Path(source).resolve() for source in sources]
    limits = dict(area_um2=area_limit, energy_proxy_ff=energy_limit_ff)
    if (not sources or replay and reuse or rounds < 0 or min(beam, moves_per_parent, threads, target_ps) < 1 or
            guard_ps < 30 or advance_ps < 1 or eval_width_ps <= 40 or route_budget < 0 or
            not 0.1 <= util <= 0.5 or liberty.name != mapper.TT or
            any(v is not None and (not isfinite(v) or v <= 0) for v in limits.values())):
        raise ValueError("invalid closure inputs or search limits")
    if not (replay or reuse) and route_budget < len(sources):
        raise ValueError("route budget must cover all seeds")
    if trace is not None and (len(sources) != 1 or not (reuse or replay)):
        raise ValueError("trace feedback requires a single saved seed")
    if proposal_file is not None and (not replay or rounds != 1):
        raise ValueError("recorded proposals require one replay round")
    recorded = _read(Path(proposal_file)) if proposal_file is not None else None
    settings = dict(guard_ps=guard_ps, eval_width_ps=eval_width_ps, advance_ps=advance_ps)
    platform = {name: digest(liberty.parent / name) for name in route.PLATFORM}
    out.mkdir(parents=True, exist_ok=False)
    result = dict(variants=[], rejected=[], proposed=[], selected=[], best=None,
                  route_budget=route_budget, routes_used=0, target_ps=target_ps,
                  area_limit_um2=area_limit, energy_limit_ff=energy_limit_ff, **settings,
                  rounds=rounds, beam=beam, moves_per_parent=moves_per_parent,
                  replay=replay, reuse=reuse, util=util, threads=threads, wave_place=wave_place,
                  wave_route=wave_route, ranking="projected" if trace is not None else "static",
                  platform_sha256=platform, training_sha256=digest(search.TRAIN),
                  rtl_sha256=digest(mapper.RTL), trace=str(trace) if trace else None,
                  sta=subprocess.check_output(["sta", "-version"], text=True).strip(),
                  yosys=subprocess.check_output(["yosys", "-V"], text=True).strip())
    seen = set()
    if recorded is not None:
        result["proposal_sha256"] = digest(Path(proposal_file))

    reference = out / "seed000"

    def rank(row):
        if trace is not None:
            row = dict(row, min_period_ps=row["projected_period_ps"])
        return search.key(row, target_ps)

    def checkpoint():
        result["variants"].sort(key=rank)
        result["selected"] = [row["variant"] for row in result["variants"][:beam]]
        result["best"] = next(iter(result["selected"]), None)
        route.write_json(out / "closure.json", result)

    def estimate(folder, row, placement=None):
        score, predicted = _score(folder, liberty, settings, limits, placement=placement)
        row.update(score)
        if trace is not None:
            predicted = _project(folder, row, predicted, reference=reference)
        _plans(folder, wave_place, wave_route, predicted)
        (folder / "schedule.json").rename(folder / "estimated_schedule.json")
        row["estimated_schedule_sha256"] = digest(folder / "estimated_schedule.json")
        route.write_json(folder / "estimate.json", row)

    def evaluate(row, source=None):
        folder = out / row["variant"]
        try:
            if source is not None:
                search.seed(folder, source)
            search._banks(folder, liberty)
            moves.prove(folder, liberty)
            if source is not None and (replay or reuse):
                shutil.copytree(source / "route", folder / "route")
            else:
                if source is not None:
                    estimate(folder, row.copy())
                result["routes_used"] += 1
                _route(folder, liberty, util, threads)
            summary = _audit(folder, platform)
            score, schedule = _score(folder, liberty, settings, limits, extracted=True)
            if score["area_um2"] != round(summary["cell_area_um2"], 6):
                raise ValueError("score disagrees with measured area")
            row.update(score, route_sha256=summary["sha256"], proved=True,
                       schedule_sha256=digest(folder / "schedule.json"))
            if trace is not None:
                _project(folder, row, schedule, trace=Path(trace) if source is not None else None,
                         reference=reference)
            route.write_json(folder / "score.json", row)
            result["variants"].append(row)
            seen.add(row["mapped_sha256"])
        except REJECTIONS as error:
            _reject(result, row, error)
        checkpoint()

    for index, source in enumerate(sources):
        evaluate(dict(variant=f"seed{index:03d}", source=str(source), round=0), source)

    def edits_for(parent, schedule, iteration):
        if recorded is None:
            for index, move in enumerate(search.propose(parent, schedule, liberty, moves_per_parent)):
                yield f"{parent.name}_r{iteration}_{index:03d}", move, None
            return
        source = next(row for row in recorded["variants"] if row["variant"] == parent.name)
        if source["spef_sha256"] != digest(parent / "route/design.spef"):
            raise ValueError(f"recorded edits require the original route for {parent.name}")
        prefix = f"{parent.name}_r{iteration}_"
        for row in recorded["proposed"]:
            if row["parent"] == parent.name and row["round"] == iteration:
                suffix = row["variant"].removeprefix(prefix)
                if not suffix.isdecimal() or row["variant"] != prefix + suffix:
                    raise ValueError("invalid recorded proposal name")
                yield row["variant"], row["move"], row["mapped_sha256"]

    expanded = set()
    for iteration in range(1, rounds + 1):
        if not replay and result["routes_used"] >= route_budget:
            break
        proposals = []
        for name in result["selected"]:
            if name in expanded:
                continue
            expanded.add(name)
            parent = out / name
            feedback = parent / "feedback.json"
            schedule = _read(feedback if feedback.exists() else parent / "schedule.json")
            for variant, move, expected in edits_for(parent, schedule, iteration):
                row = dict(variant=variant, parent=name, round=iteration, move=move)
                folder = out / row["variant"]
                try:
                    search.apply(parent, folder, liberty, move)
                    mapped = digest(folder / "mapped.v")
                    if expected is not None and mapped != expected:
                        raise ValueError("recorded edit produced a different mapping")
                    if mapped in seen:
                        raise ValueError("duplicate mapping")
                    estimate(folder, row, parent / "route/placement.json")
                    seen.add(mapped)
                    proposals.append(row)
                except REJECTIONS as error:
                    _reject(result, row, error)
        proposals.sort(key=rank)
        result["proposed"].extend(proposals)
        checkpoint()
        if replay or not proposals:
            break
        for proposal in proposals[:beam]:
            if result["routes_used"] >= route_budget:
                break
            row = {key: proposal[key] for key in ("variant", "parent", "move", "round")}
            evaluate(row)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="fresh output directory")
    parser.add_argument("sources", type=Path, nargs="+", help="mapped dot directories with proof inputs")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get(
        "SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--beam", type=int, default=2)
    parser.add_argument("--moves-per-parent", type=int, default=8)
    parser.add_argument("--route-budget", type=int, default=4)
    parser.add_argument("--target-ps", type=int, default=1000)
    parser.add_argument("--area-limit", type=float, help="maximum cell area in µm²")
    parser.add_argument("--energy-limit-ff", type=float, help="maximum charged fF per word")
    parser.add_argument("--guard-ps", type=int, default=30)
    parser.add_argument("--eval-width-ps", type=int, default=155)
    parser.add_argument("--advance-ps", type=int, default=110)
    parser.add_argument("--util", type=float, default=0.47826086956521746)
    parser.add_argument("--threads", type=int, default=4)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reuse", action="store_true", help="use existing seed routes")
    mode.add_argument("--replay", action="store_true", help="audit and propose without routing")
    parser.add_argument("--trace", type=Path, help="matching TT trial for a single saved seed")
    parser.add_argument("--proposal-file", type=Path, help="replay recorded edits from a closure report")
    parser.add_argument("--no-wave-place", dest="wave_place", action="store_false")
    parser.add_argument("--wave-route", action="store_true", help="use pulse-aware routing")
    args = parser.parse_args()
    result = optimize(**vars(args))
    print(json.dumps(dict(best=result["best"], selected=result["selected"],
                          routes_used=result["routes_used"], rejected=len(result["rejected"]),
                          report=str(args.out / "closure.json")), indent=2))
    return int(result["best"] is None)


if __name__ == "__main__":
    raise SystemExit(main())
