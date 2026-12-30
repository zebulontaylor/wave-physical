"""Bind coupled registered variation measurements to a passing automatic schedule."""

from hashlib import sha256
import json
from pathlib import Path

from surfing.compile import emit
from surfing.compile_io import check, schedule
from surfing.compile_ocv import registered, stresses
from surfing.compile_ocv.__main__ import passed
from surfing.readout.registered import capture_failure
from surfing.registered_pvt import limits

HERE = Path(__file__).resolve().parent
CASES = tuple(stresses([1], 25))


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def capture(base, path, key):
    """Check every local clock at the same index, including drain and held outputs."""
    bits = range(base["coverage"]["receivers"])
    d = dict(
        base,
        capture_q=[f"out{i}" for i in bits],
        capture_clocks=[f"pin_xout{i}_clk" for i in bits],
        pins=dict(
            q=[f"pin_xout{i}_d" for i in bits],
            outputs=[[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in bits],
        ),
    )
    if digest(path) != key:
        raise ValueError("different register pin events")
    try:
        bank = check.capture(d, read(path))
    except ValueError as err:
        return {}, str(err)
    return bank, capture_failure(bank)


def nominal(root):
    """Reject an unfinished, estimated or failed run before the first model probe."""
    plan = read(root / "schedule.json")
    if (
        not plan.get("balance")
        or not plan["passed"]
        or plan["errors"]
        or plan["verdict"] != "pass"
        or plan["corner"] != "tt"
        or not plan["holdout"]
        or not plan["selected"]
        or plan["frozen_sha256"] != digest(root / "frozen.json")
    ):
        raise ValueError("need a successful balanced TT search and holdout")
    frozen = read(root / "frozen.json")
    if (
        frozen["training"] != plan["trials"][-1]
        or frozen["schedule"] != plan["selected"]
        or frozen["corner"] != "tt"
        or not frozen["annotation"]["coupled"]
        or frozen["annotation"]["mode"] != "extracted"
        or frozen["annotation"]["ideal"]
        or frozen["annotation"]["output_load_ff"] != 6
    ):
        raise ValueError("expected a frozen, extracted signal route")
    reports = []
    for record, name in (
        (frozen["training"], f"trial-{len(plan['trials'])-1}"),
        (plan["holdout"], "holdout"),
    ):
        folder = root / name
        r = read(folder / "results.json")
        registered.validate(r)
        brief = schedule.brief(r, folder, r)
        selected = schedule.setting(
            r["source"]["period_ps"], r["cycles"], r["read_delay_ps"], phase_ps=r["data_offset_ps"]
        )
        if (
            r["corner"] != "tt"
            or not passed(r)
            or not schedule.qualify(brief, r, True)
            or brief != record
            or selected != plan["selected"]
            or r["annotation"] != frozen["annotation"]
            or not r["drivers"]["passed"]
            or r["tail"]["quiet_ps"] <= 0
            or limits.launch("tt", r["input"], brief["period_ps"]) != r["launch"]
            or any(word["bad_bits"] for frame in r["port_samples"] for word in frame)
            or capture(r, folder / "pins.json", r["events_sha256"]) != (r["output"], None)
        ):
            raise ValueError(f"unqualified or changed {name}")
        reports.append(r)
    train, held = reports
    if set(train["source"]["words"]) & set(held["source"]["words"]) or any(
        train[k] != held[k]
        for k in ("graph_sha256", "includes_sha256", "profile", "high_ps", "cells", "step_ps")
    ):
        raise ValueError("holdout must use the same circuit and new words")
    return held


def inputs(graph, baseline):
    g = read(graph)
    if (
        sha256(json.dumps(g, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        != baseline["graph_sha256"]
    ):
        raise ValueError("logical graph differs from registered holdout")
    if [emit.evaluate(g, w)[1] for w in baseline["source"]["words"]] != baseline["expected"]:
        raise ValueError("different arithmetic reference")
    return g


def measured(base, row, path):
    """Keep a failed stress case visible even when the registered words are correct."""
    reserve = 2 * base["step_ps"]
    if row["input"] is None:
        if not row["errors"].get("input") or row["launch_reserve_met"]:
            raise ValueError("missing launch evidence")
        pre = post = None
    else:
        launch = limits.launch("tt", row["input"], base["source"]["period_ps"])
        slack = launch["slack_ps"]
        pre = min(slack["tx_pre"], slack["ext_pre"])
        post = min(slack["tx_post"], slack["ext_post"])
        if (
            row["launch_slack_ps"] != slack
            or row["launch_reserve_met"] != (min(pre, post) >= reserve)
            or launch["passed"] == ("input" in row["errors"])
        ):
            raise ValueError("wrong launch constraint or reserve")
    if row["events_sha256"]:
        output, reason = capture(base, path, row["events_sha256"])
        if (
            output.get("budget_ps") != row["capture_budget_ps"]
            or output.get("margin_ps") != row["capture_margin_ps"]
            or reason != row["errors"].get("capture")
        ):
            raise ValueError("wrong output timing")
    elif not row["errors"].get("capture"):
        raise ValueError("missing capture events")
    if row["verdict"] != ("fail" if row["errors"] else "pass"):
        raise ValueError("electrical verdict disagrees with errors")
    if not row["errors"]:
        if (
            not row["drivers_passed"]
            or row["quiet_ps"] <= 0
            or row["q_guard_bad_bits"] != [0] * 3
            or not row["q_margin_ps"]
            or min(row["q_margin_ps"]) < 20
            or set(row["quality"]) != set(base["quality"])
        ):
            raise ValueError("incomplete clock or output check")
        for k, (n, want, missing, peak, low) in row["quality"].items():
            if (
                n != want
                or n != base["quality"][k]["expected_rises"]
                or missing
                or (n and not (peak >= 1.62 and low < 0.18))
            ):
                raise ValueError(f"wrong pulse coverage or amplitude on {k}")
    return dict(
        passed=passed(row),
        electrical=row["verdict"],
        pre_ps=pre,
        post_ps=post,
        capture_margin_ps=row["capture_margin_ps"],
        wrong_bits=row["q_guard_bad_bits"],
        errors=row["errors"],
    )


def audit(root, archive):
    base = nominal(root)
    data = read(archive / "summary.json")
    src, ann = base["source"], base["annotation"]
    width = str(src["high_ps"])
    hw = data["registered"]
    ref = {k: base[k] for k in ("deck_sha256", "samples_sha256", "verdict", "errors", "energy_pj")}
    if (
        data["frozen_sha256"] != digest(root / "holdout" / "results.json")
        or data["nominal"] != {width: dict(ref, launch_reserve_met=True)}
        or any(
            data[k] != base[k]
            for k in (
                "corner",
                "profile",
                "graph_sha256",
                "name",
                "read_ps",
                "data_offset_ps",
                "step_ps",
                "supply_v",
                "temperature_c",
            )
        )
        or any(data[k] != ann[k] for k in ("route", "spef_sha256", "coupling_caps"))
        or any(hw[k] != base[k] for k in ("cycles", "read_delay_ps", "useful"))
        or hw["launch_reserve_ps"] != 2 * base["step_ps"]
        or hw["hd_cells"] != ann["hd_cells"]
        or data["words"] != src["words"]
        or data["period_ps"] != src["period_ps"]
        or data["guard_ps"] != 20
        or hw["port_bits"] != base["coverage"]["receivers"] * base["useful"]
    ):
        raise ValueError("changed circuit, source or timing")
    inv = data["inventory"]
    if (
        inv["model_pins_sha256"] != digest(HERE.parent / "models.sha256")
        or hw["hd_pins_sha256"] != digest(HERE.parent / "reference/models.sha256")
        or inv["devices"] != sum(inv["bins"].values())
        or inv["parameter_count"]
        != sum(n * (3 if k.startswith("n.") else 4) for k, n in inv["bins"].items())
        or inv["cells"] != base["cells"]
        or inv["ngspice"] != base["ngspice"]
        or inv["coverage"] != {k: v for k, v in base["coverage"].items() if k != "observed_patterns"}
        or set(data["trials"]) != {key for key, _, _ in CASES}
    ):
        raise ValueError("different device or pulse inventory")
    trials = {}
    models = set()
    samples = {base["samples_sha256"]}
    for label, seed, mv in CASES:
        case = data["trials"][label]
        if (case["seed"], case["data_mv"], case["timing_mv"]) != (seed, mv, -mv) or set(
            case["widths_ps"]
        ) != {width}:
            raise ValueError("wrong device variation or clock width")
        row = case["widths_ps"][width]
        models.add(case["model"]["readback_sha256"])
        samples.add(row["samples_sha256"])
        trials[label] = measured(base, row, archive / "pins" / (label + ".json"))
    verdict = all(v["passed"] for v in trials.values())
    if len(models) != len(CASES) or len(samples) != len(CASES) + 1 or data["passed"] != {width: verdict}:
        raise ValueError("duplicate measurement or wrong aggregate verdict")
    return dict(
        passed=verdict,
        trials=trials,
        period_ps=src["period_ps"],
        read_ps=base["read_ps"],
        bits=hw["port_bits"],
    )
