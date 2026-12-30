"""Bound route trials and choose a trained circuit before evaluating any new inputs."""

import json
import subprocess
import sys
from argparse import ArgumentParser
from hashlib import sha256
from math import floor, isfinite
from pathlib import Path

from surfing.wires.report import digest

from . import execute
from .planner import Recipe
from .ranking import OBJECTIVE, compare, read
from .recovery import step
from .route import write

LAB = Path(__file__).resolve().parents[3] / "wave-lab"
POLICIES = ("base", "placement", "guides", "both")


def next_policy(done, winner):
    """Test both placements before enabling guide repair on the stronger one."""
    prefer = ("both", "guides") if winner == "placement" else ("guides", "both")
    return next(p for p in ("base", "placement", *prefer) if p not in done)


def command(args, trial, policy, recipe, timeout, *, reuse=None):
    cmd = [
        sys.executable,
        "-B",
        str(LAB / "scripts/surf_block.py"),
        "--auto",
        "--stop-after",
        "train",
        "--out",
        str(trial),
        "--manifest",
        str(args.manifest),
        "--rtl",
        *map(str, args.rtl),
        "--corner",
        args.corner,
    ]
    if reuse is not None:
        cmd.extend(["--route", str(reuse)])
    else:
        cmd.extend(
            [
                "--routed",
                "--attempts",
                "1",
                "--placement",
                "optimized" if policy in ("placement", "both") else "baseline",
                "--placement-seed",
                str(recipe.seed),
                "--utilization",
                str(recipe.utilization),
                "--timeout",
                str(timeout),
                "--lock-timeout",
                str(args.lock_timeout),
            ]
        )
        if policy in ("guides", "both"):
            cmd.append("--guides")
        if args.stagnation:
            cmd.extend(["--stagnation", str(args.stagnation)])
    if args.merge:
        cmd.append("--merge")
    if args.tight:
        cmd.append("--tight")
    if args.train:
        cmd.extend(["--train", str(args.train)])
    else:
        cmd.extend(["--seed", str(args.seed)])
    for key in ("periods", "duties", "offsets"):
        if values := getattr(args, key):
            cmd.extend(["--" + key, *map(str, values)])
    return cmd


def training(trial, run):
    """Use only a completed training stage with a checked frozen read code."""
    if run["status"] != "pass" or run["completed"] != "train" or "holdout" in run["stages"]:
        raise ValueError(f"{trial} is not a training-only run")
    stages = run["stages"]
    for stage in ("policy", "graph", "vectors", "route", "evaluate", "train"):
        if stages[stage]["status"] != "pass":
            raise ValueError(f"incomplete training stage {stage}")
    lower = Path(stages["graph"]["graph"])
    route = Path(stages["route"]["folder"])
    report = trial / stages["evaluate"]["folder"] / "results.json"
    decision = stages["train"]
    plan = read(trial / "plan.json")
    for file, expected in (
        (lower, stages["graph"]["file_sha256"]),
        (trial / "training.hex", stages["vectors"]["vectors_sha256"]),
        (route / "audit.json", stages["route"]["audit_sha256"]),
        (report, stages["evaluate"]["results_sha256"]),
        (trial / "plan.json", decision["plan_sha256"]),
    ):
        if digest(file) != expected:
            raise ValueError(f"changed training record {file}")
    if (
        not decision["check"]["ok"]
        or decision["delay_ps"] != plan["prediction"]["delay_ps"]
        or decision["code"] != plan["prediction"]["code"]
        or read(report)["samples_sha256"] != plan["training"]["samples_sha256"]
    ):
        raise ValueError("frozen timing plan differs from the audited training sweep")
    return lower, report, (decision["delay_ps"], decision["check"]["reserve_ps"])


def bind_policy(trial, run, ledger, item):
    """Allow only the declared placement and solver settings to vary across trials."""
    policy = read(trial / "policy.json")
    key = digest(trial / "policy.json")
    if run.get("policy_sha256") != key:
        raise ValueError("training policy changed after compilation")
    item["policy_sha256"] = key
    for field in ("placement", "placement_seed", "utilization", "guides", "timeout"):
        policy["settings"].pop(field, None)
    common = sha256(json.dumps(policy, sort_keys=True, allow_nan=False).encode()).hexdigest()
    if ledger.setdefault("common_policy_sha256", common) != common:
        raise ValueError("compiler sources, training settings or tools differ across trials")
    if "evaluate" not in run["stages"]:
        return
    schedule = read(trial / "schedule.json")
    selected = read(trial / "selection.json")
    if (
        digest(trial / "selection.json") != run["stages"]["evaluate"]["selection_sha256"]
        or schedule["graph_sha256"] != run["graph_sha256"]
        or any(selected[k] != value for k, value in schedule.items())
    ):
        raise ValueError("selection differs from its declared timing grid")
    for name, path in (
        ("timing", trial / "schedule.json"),
        ("vectors", trial / "training.hex"),
        ("lower", Path(run["stages"]["graph"]["graph"])),
    ):
        actual = digest(path)
        if ledger.setdefault(name + "_sha256", actual) != actual:
            raise ValueError(f"changed {name} across trials")


def search(args):
    """Spend a bounded solver budget. Preserve every failure and rank completed trials."""
    recipe = Recipe(args.utilization, args.placement_seed)
    if args.route_seconds <= 0 or args.timeout <= 0 or args.lock_timeout <= 0:
        raise ValueError("solver and queue limits must be positive")
    if args.stagnation and args.stagnation < 3:
        raise ValueError("stagnation must be zero or at least three")
    reuse = args.reuse or []
    if reuse and (len(reuse) > len(POLICIES) or len({p.resolve() for p in reuse}) != len(reuse)):
        raise ValueError("provide up to four distinct existing routes")
    budget = len(reuse) or args.routes or 2
    args.out.mkdir(parents=True)
    ledger = {
        "trials": [],
        "objective": OBJECTIVE,
        "solver_budget_seconds": 0 if reuse else args.route_seconds,
        "max_routes": budget,
        "winner": None,
        "winner_folder": None,
        "status": "running",
    }
    path = args.out / "search.json"
    write(path, ledger)
    done, eligible = set(), []
    relaxation = 0
    remaining = args.route_seconds
    try:
        for i in range(budget):
            if remaining < 1:
                break
            policy = f"replay{i + 1}" if reuse else next_policy(done, ledger["winner"])
            trial = args.out / f"{i + 1:02d}_{policy}"
            layout = reuse[i] if reuse else trial / "layout"
            settings = step(recipe, relaxation)
            cmd = command(
                args,
                trial,
                policy,
                settings,
                min(floor(remaining), args.timeout),
                reuse=layout if reuse else None,
            )
            item = {"policy": policy, "folder": trial.name, "command": cmd}
            ledger["trials"].append(item)
            write(path, ledger)
            result = subprocess.run(cmd, check=False)
            run = read(trial / "run.json")
            item.update(solver_seconds=0.0, run_sha256=digest(trial / "run.json"))
            bind_policy(trial, run, ledger, item)
            if not reuse:
                if not (layout / "execution.json").is_file():
                    if (
                        run.get("failed_stage") == "route"
                        and (layout / "placement_failure.json").is_file()
                        and read(layout / "placement_failure.json")["failure"] == "NoFit"
                    ):
                        item.update(
                            status="retryable", error=read(layout / "placement_failure.json")["error"]
                        )
                        relaxation += 1
                        continue
                    raise ValueError(f"compiler failed before routing, see {trial / 'run.json'}")
                execution = read(layout / "execution.json")
                elapsed = execution.get("openroad_seconds", 0)
                if not isfinite(elapsed) or elapsed < 0 or (not result.returncode and elapsed <= 0):
                    raise ValueError("invalid solver duration")
                remaining -= elapsed
                item.update(solver_seconds=elapsed, execution_sha256=digest(layout / "execution.json"))
            if result.returncode:
                if not reuse and run.get("failed_stage") == "route" and execute.retryable(layout):
                    item.update(status="retryable", error=execution["error"])
                    relaxation += 1
                    continue
                if (
                    run.get("failed_stage") == "evaluate"
                    and (trial / "selection.json").is_file()
                    and read(trial / "selection.json")["status"] == "inhibit"
                ):
                    item.update(status="training_rejected", selection_sha256=digest(trial / "selection.json"))
                    done.add(policy)
                    continue
                raise ValueError(f"unexpected compiler failure, see {trial / 'run.json'}")
            if Path(run["stages"]["route"]["folder"]).resolve() != layout.resolve():
                raise ValueError("training used an unexpected route")
            lower, report, frozen = training(trial, run)
            eligible.append((policy, layout, report, frozen))
            done.add(policy)
            ranked = compare(lower, trial / "training.hex", eligible)
            winner = ranked["selection"]["winner"]
            if winner is None:
                raise ValueError("training stage and route ranking disagree")
            item.update(status="eligible", leader=winner)
            folder = next(
                i["folder"] for i in ledger["trials"] if i["policy"] == winner and i["status"] == "eligible"
            )
            ledger.update(winner=winner, winner_folder=folder, ranking=ranked)
            if args.first_pass:
                break
        if ledger["winner"] is None:
            raise ValueError("no eligible route within the search budget")
        ledger["status"] = "selected"
        return args.out / ledger["winner_folder"]
    except Exception as error:
        ledger.update(
            status="failed", error=str(error), failure=type(error).__name__, winner=None, winner_folder=None
        )
        raise
    finally:
        write(path, ledger)


def main():
    parser = ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    rank = modes.add_parser("rank", help="compare existing routes without starting a solver")
    rank.add_argument("graph", type=Path)
    rank.add_argument("vectors", type=Path)
    rank.add_argument(
        "--candidate", nargs=3, action="append", required=True, metavar=("LABEL", "ROUTE", "TRAINING_JSON")
    )
    rank.add_argument("--out", required=True, type=Path)
    run = modes.add_parser("run", help="compile routes from registered RTL and train them")
    run.add_argument("--manifest", required=True, type=Path)
    run.add_argument("--rtl", nargs="+", required=True, type=Path)
    run.add_argument("--out", required=True, type=Path)
    inputs = run.add_mutually_exclusive_group()
    inputs.add_argument("--train", type=Path)
    inputs.add_argument("--seed", default=1, type=int, help="training vector generator seed")
    run.add_argument("--merge", action="store_true")
    run.add_argument("--tight", action="store_true")
    run.add_argument("--corner", choices=("tt", "ss", "ff"), default="tt")
    for key in ("periods", "duties", "offsets"):
        run.add_argument("--" + key, nargs="+", type=int)
    budget = run.add_mutually_exclusive_group()
    budget.add_argument("--routes", type=int, choices=range(1, 5), help="new solver trials (default 2)")
    budget.add_argument(
        "--reuse",
        type=Path,
        action="append",
        metavar="ROUTE",
        help="retrain a routed layout without OpenROAD, repeat for up to four routes",
    )
    run.add_argument("--route-seconds", type=int, default=execute.TIMEOUT)
    run.add_argument("--timeout", type=int, default=execute.TIMEOUT)
    run.add_argument("--lock-timeout", type=int, default=execute.LOCK_TIMEOUT)
    run.add_argument("--stagnation", type=int, default=0)
    run.add_argument("--utilization", type=float, default=0.55)
    run.add_argument("--placement-seed", type=int, default=37)
    run.add_argument("--first-pass", action="store_true", help="stop at the first qualified layout")
    args = parser.parse_args()
    try:
        if args.mode == "rank":
            if args.out.exists():
                raise ValueError("select a new ranking output")
            records = [(name, Path(folder), Path(report), None) for name, folder, report in args.candidate]
            args.out.parent.mkdir(parents=True, exist_ok=True)
            try:
                result = compare(args.graph, args.vectors, records)
            except (OSError, TypeError, KeyError, ValueError, RuntimeError) as error:
                write(
                    args.out,
                    {
                        "objective": OBJECTIVE,
                        "status": "invalid",
                        "selection": {"winner": None, "reason": str(error)},
                        "failure": type(error).__name__,
                    },
                )
                raise
            write(args.out, result)
            print(result["selection"]["winner"], args.out)
            return int(result["selection"]["winner"] is None)
        print(search(args))
        return 0
    except (OSError, TypeError, KeyError, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
