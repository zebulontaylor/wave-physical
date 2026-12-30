"""Rank proved graph implementations of one RTL region using training data only."""

import json
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from surfing.compile.emit import vectors
from surfing.wires.report import digest

from .ranking import OBJECTIVE, read, select

# Only implementation choices and the remaining solver time may differ.
VARIABLE = {"mapper", "score", "optimize", "duplicate", "capture_lead", "scheduler", "spread", "timeout"}


def checked(path, key):
    if digest(path) != key:
        raise ValueError(f"changed input or measurement {path}")
    return read(path)


def direct(path, stages):
    """Authenticate the measured result and the selected common receiver read."""
    decision = stages["train"]
    evaluation = stages["evaluate"]
    plan = checked(path / "plan.json", decision["plan_sha256"])
    selection = checked(path / "selection.json", evaluation["selection_sha256"])
    folder = evaluation["folder"]
    if not folder.startswith("training_") or Path(folder).name != folder:
        raise ValueError("expected a training timing sweep")
    report = checked(path / folder / "results.json", evaluation["results_sha256"])
    if (
        report["q"]["fixed"]
        or selection["status"] != "selected"
        or not decision["check"]["ok"]
        or report["source"]["period_ps"] != selection["period_ps"]
        or report["data_offset_ps"] != selection["offset_ps"]
        or report["source"]["high_ps"] != selection["high_ps"]
        or any(
            selection[k] != plan["prediction"][k] or decision[k] != selection[k] for k in ("code", "delay_ps")
        )
        or any(report[k] != plan["training"][k] for k in ("samples_sha256", "deck_sha256"))
    ):
        raise ValueError("inconsistent training read")
    margins = [
        decision["check"]["reserve_ps"],
        report["launch"]["min_setup_ps"],
        report["launch"]["min_hold_ps"],
    ]
    return report, margins, decision["delay_ps"], evaluation["results_sha256"]


def clocked(path, stages):
    """Use the frozen HD capture edge, with the measured launch and capture margins."""
    work = path / "registered"
    schedule = checked(work / "schedule.json", stages["registered"]["schedule_sha256"])
    if (
        schedule.get("holdout") is not None
        or not schedule["passed"]
        or schedule["errors"]
        or not schedule["selected"]
    ):
        raise ValueError("expected a passing training-only registered schedule")
    frozen = checked(work / "frozen.json", schedule["frozen_sha256"])
    last = schedule["trials"][-1]
    if (
        last != frozen["training"]
        or not last["passed"]
        or not last.get("qualified", True)
        or any(last[k] != v for k, v in schedule["selected"].items())
        or schedule["selected"] != frozen["schedule"]
        or last["path"] != f"trial-{len(schedule['trials']) - 1}"
    ):
        raise ValueError("registered training does not match the frozen schedule")
    report = checked(work / last["path"] / "results.json", last["results_sha256"])
    if (
        not report["passed"]
        or not report["drivers"]["passed"]
        or not report["output"]["passed"]
        or not report["launch"]["passed"]
        or report["annotation"] != frozen["annotation"]
        or report["source"]["period_ps"] != last["period_ps"]
        or report["cycles"] != last["cycles"]
        or report["read_delay_ps"] != last["read_delay_ps"]
        or any(last[k] != report[k] for k in ("deck_sha256", "samples_sha256", "graph_sha256", "read_ps"))
    ):
        raise ValueError("registered training report differs from the selected trial")
    margins = list(report["launch"]["slack_ps"].values())
    margins.extend(report["output"]["margin_ps"][k] for k in ("setup", "hold", "low", "high"))
    return report, margins, last["read_ps"], last["results_sha256"]


def layout_metrics(run, result, read_ps):
    """Compare like physical evidence. Extracted wire metrics require an audited route."""
    stages = run["stages"]
    routed = "route" in stages
    stage = stages["route" if routed else "place"]
    path = Path(stage["folder"])
    plan = checked(path / "preflight.json", stage["preflight_sha256"])
    fields = ("cell_area_um2", "placed_core_area_um2")
    if any(run["design"][k] != plan[k] for k in fields):
        raise ValueError("measured area differs from placement")
    metrics = {"cell_um2": plan["cell_area_um2"], "row_um2": plan["placed_core_area_um2"], "read_ps": read_ps}
    wires = result["annotation"]
    if routed:
        audit = checked(path / "audit.json", stage["audit_sha256"])
        if (
            not audit["routed"]
            or audit["router_violations"]
            or not wires["coupled"]
            or any(plan[k] != audit[k] for k in fields)
            or digest(path / "routed.spef") != run["spef_sha256"]
            or audit["annotation"]["spef_sha256"] != run["spef_sha256"]
            or wires["spef_sha256"] != run["spef_sha256"]
        ):
            raise ValueError("incomplete or mismatched extracted layout")
        metrics.update(
            wire_um=sum(audit["wire_length_um"].values()), wire_ff=wires["ground_ff"] + wires["coupling_ff"]
        )
        for group in ("data", "leaf"):
            stats = audit["statistics"][group]
            metrics[group + "_ff"] = stats["cap_ff"]["maximum"]
            metrics[group + "_ohm"] = stats["max_res_ohm"]["maximum"]
        if "pair_delta_ff" in audit:
            metrics["pair_delta_ff"] = audit["pair_delta_ff"]["maximum"]
    elif not (wires.get("ideal") or wires.get("mode") == "estimated") or wires.get("coupled"):
        raise ValueError("unexpected training parasitics without a route")
    return metrics


def inspect(path):
    run = read(path / "run.json")
    stages = run["stages"]
    if (
        run["status"] != "pass"
        or run["completed"] != "train"
        or "holdout" in stages
        or any(stage["status"] != "pass" for stage in stages.values())
    ):
        raise ValueError(f"{path} is not a completed training-only run")
    policy = checked(path / "policy.json", run["policy_sha256"])
    settings = policy["settings"]
    if not settings["auto"]:
        raise ValueError("an automatic schedule is required")
    proof = stages["graph"]
    mapping = checked(path / "mapping.json", proof["mapping_sha256"])
    graph = checked(Path(proof["graph"]), proof["file_sha256"])
    canonical = sha256(json.dumps(graph, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if (
        mapping["graph_sha256"] != canonical
        or run["graph_sha256"] != canonical
        or not mapping["proof"]
        or mapping["proof"] == "failed"
        or proof["proof"] != mapping["proof"]
        or digest(path / "logic/surf_miter.sv") != proof["miter_sha256"]
        or digest(path / "manifest.json") != proof["manifest_sha256"]
        or any(digest(Path(file)) != key for file, key in proof["rtl_sha256"].items())
    ):
        raise ValueError("changed RTL or missing proof of the selected implementation")
    registered = settings["registered"]
    result, margins, read_ps, report_hash = (clocked if registered else direct)(path, stages)
    train = path / "training.hex"
    rows = vectors(train)
    n = result["useful"] if registered else result["coverage"]["launches"]
    src = result["source"]
    if (
        digest(train) != stages["vectors"]["vectors_sha256"]
        or n != len(rows)
        or list(zip(src["words"][:n], result["expected"][:n], strict=True)) != rows
        or result["corner"] != settings["corner"]
        or result["graph_sha256"] != canonical
        or result["verdict"] != "pass"
        or result["errors"]
    ):
        raise ValueError("training graph, verdict, corner or stimulus mismatch")
    core = result["core"] if registered else result
    for field in ("gap", "overlap"):
        value = core["inputs_at_half_supply"].get(field, {}).get("ps")
        if value is not None:
            margins.append(value)
    ext, vdd = core["data_extrema"], result["supply_v"]
    voltage = min(0.1 * vdd - ext["highest_trough"]["v"], ext["lowest_peak"]["v"] - 0.9 * vdd)
    metrics = layout_metrics(run, result, read_ps)
    row = {
        "verdict": "pass",
        "errors": {},
        "graph_sha256": canonical,
        "training_sha256": report_hash,
        "run_sha256": digest(path / "run.json"),
        "policy_sha256": run["policy_sha256"],
        "selected": mapping["selected"],
        "period_ps": src["period_ps"],
        "stop_ps": src["stop_ps"],
        "physical": metrics,
        "pj_per_launch": result["energy_pj"] / n,
        "time_margin_ps": min(margins),
        "voltage_margin_v": round(voltage, 7),
        "choices": {k: settings[k] for k in sorted(VARIABLE) if k in settings},
    }
    common = {
        "settings": {k: v for k, v in settings.items() if k not in VARIABLE},
        "manifest_sha256": proof["manifest_sha256"],
        "rtl_sha256": list(proof["rtl_sha256"].values()),
        "vectors_sha256": digest(train),
        "launch": graph["launch"],
        "capture": graph["capture"],
        "routed": "route" in stages,
        "step_ps": result["step_ps"],
        "profile": result["profile"],
        "versions": policy["versions"],
        "platform_sha256": policy["platform_sha256"],
        "models": result["includes_sha256"],
        "ngspice": result["ngspice"],
    }
    return row, common, policy["sha256"]


def compare(paths):
    """Keep contender order for ties. Reject a comparison across different experiments."""
    rows, sources, common = {}, {}, None
    for i, path in enumerate(paths):
        row, facts, files = inspect(path)
        if common is not None and facts != common:
            fields = sorted(k for k in facts if facts[k] != common[k])
            raise ValueError(f"candidate {i} differs in {fields}")
        for name, key in files.items():
            if sources.setdefault(name, key) != key:
                raise ValueError(f"candidate {i} compiler changed in {name}")
        common = facts
        rows[i] = row
    if not rows:
        raise ValueError("no qualified training candidates")
    decision = select(rows, common["step_ps"])
    return {
        "winner": decision["winner"],
        "objective": dict(
            OBJECTIVE, order=[*OBJECTIVE["order"][:-1], "input order"], variable=sorted(VARIABLE)
        ),
        "candidates": list(rows.values()),
        "shared": common,
        "selection": decision,
        "compiler_sha256": sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest(),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+", metavar="TRAIN_RUN")
    args = parser.parse_args()
    try:
        print(json.dumps(compare(args.runs), sort_keys=True, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, IndexError, RuntimeError) as error:
        print(
            json.dumps(
                {"winner": None, "status": "invalid", "reason": str(error), "failure": type(error).__name__}
            )
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
