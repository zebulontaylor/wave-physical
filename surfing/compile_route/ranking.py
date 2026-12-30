"""Rank coupled training results on identical logic, generated cells and input words."""

import json
from math import isfinite

from surfing.compile import emit
from surfing.compile.check import GUARD_PS
from surfing.wires.report import digest

from .route import check_hardware

OBJECTIVE = {
    "version": 1,
    "gate": "passing training sweep",
    "minimize": "period_ps",
    "margin": "maximum time_margin_ps minus one step_ps",
    "cost": "(value - minimum) / maximum, zero when constant",
    "energy": "pj_per_launch only for identical stop_ps",
    "order": [
        "minimum worst penalty",
        "minimum sum of penalties",
        "maximum voltage_margin_v",
        "lexicographic label",
    ],
}


def read(path):
    return json.loads(path.read_bytes())


def physical(audit):
    """Wire capacitances exclude intrinsic devices. Count each coupler once."""
    stats = audit["statistics"]
    wires = audit["annotation"]
    return {
        "row_um2": audit["placed_core_area_um2"],
        "wire_um": round(sum(audit["wire_length_um"].values()), 3),
        "wire_ff": round(wires["ground_ff"] + wires["coupling_ff"], 6),
        "data_ff": stats["data"]["cap_ff"]["maximum"],
        "leaf_ff": stats["leaf"]["cap_ff"]["maximum"],
        "data_ohm": stats["data"]["max_res_ohm"]["maximum"],
        "leaf_ohm": stats["leaf"]["max_res_ohm"]["maximum"],
        "pair_delta_ff": audit["pair_delta_ff"]["maximum"],
    }


def measure(lower, vectors, folder, training, *, frozen=None):
    """Bind the report to a re-emitted training deck and the exact routed SPEF."""
    audit = read(folder / "audit.json")
    result = read(training)
    if result["q"]["fixed"]:
        raise ValueError("expected a training sweep, received a fixed read")
    if audit["profile"] not in ("tight", "folded", "weak"):
        raise ValueError("unknown cell profile")
    folded = audit["profile"] != "tight"
    weak = audit["profile"] == "weak"
    check_hardware(folder, lower, vectors, folded=folded, weak=weak)
    src = result["source"]
    period = src["period_ps"]
    rows = emit.vectors(vectors)
    tail = (src["stop_ps"] - src["rise_ps"]) // period - len(rows) + 1
    d = emit.design(
        read(lower),
        rows,
        result["corner"],
        folded=folded,
        weak=weak,
        step=result["step_ps"],
        period=period,
        high_ps=src.get("high_ps"),
        offset_ps=result["data_offset_ps"],
        tail_cycles=tail,
    )
    expected = emit.metadata(emit.layout(d, route=folder))
    for key, value in expected.items():
        if key != "pins" and value != result[key]:
            raise ValueError(f"training {key} differs from the regenerated circuit")
    if (
        result["coverage"]["launches"] != len(rows)
        or result["cells"] != audit["counts"]
        or result["verdict"] != ("fail" if result["errors"] else "pass")
    ):
        raise ValueError("inconsistent training coverage, cell counts or verdict")
    shared = {
        "graph_sha256": expected["graph_sha256"],
        "vectors_sha256": digest(vectors),
        "corner": d["corner"],
        "step_ps": d["step_ps"],
        "profile": d["profile"],
        "ngspice": result["ngspice"],
        "models": result["includes_sha256"],
        "openroad": audit["openroad"],
        "cells_sha256": audit["sha256"]["cells.lef"],
        "netlist_sha256": audit["sha256"]["graph.v"],
    }
    record = {
        "audit_sha256": digest(folder / "audit.json"),
        "training_sha256": digest(training),
        "spef_sha256": audit["annotation"]["spef_sha256"],
        "physical": physical(audit),
        "verdict": result["verdict"],
        "errors": result["errors"],
        "period_ps": period,
        "stop_ps": src["stop_ps"],
        "pj_per_launch": round(result["energy_pj"] / len(rows), 7),
    }
    if result["errors"]:
        return shared, record
    # The lab workflow checks its quantized read code and uncertainty. Raw
    # training bursts have a continuous read sweep and a 20 ps sampling guard.
    if frozen is None:
        read_ps = result["read_ps"]
        reserve = max(min(read_ps - a, b - read_ps) for a, b in result["common_q_bands_ps"]) - GUARD_PS
    else:
        read_ps, reserve = frozen
    inputs = result["inputs_at_half_supply"]
    launch = result["launch"]
    extrema, vdd = result["data_extrema"], result["supply_v"]
    gates = min(inputs["gap"]["ps"], inputs["overlap"]["ps"])
    timing = min(gates, launch["min_setup_ps"], launch["min_hold_ps"], reserve)
    voltage = min(0.1 * vdd - extrema["highest_trough"]["v"], extrema["lowest_peak"]["v"] - 0.9 * vdd)
    if min(timing, voltage) < 0 or not all(map(isfinite, (timing, voltage, read_ps, reserve))):
        raise ValueError("passing report has invalid timing or voltage margins")
    record.update(
        read_ps=read_ps,
        read_reserve_ps=round(reserve, 5),
        gate_margin_ps=gates,
        time_margin_ps=round(timing, 5),
        voltage_margin_v=round(voltage, 7),
    )
    return shared, record


def select(rows, step_ps):
    """Compare the fastest circuits within one integration step of the best margin."""
    if not isfinite(step_ps) or step_ps <= 0:
        raise ValueError("invalid transient step")
    passed = [k for k, r in rows.items() if r["verdict"] == "pass" and not r["errors"]]
    rejected = {k: "electrical_failure" for k in rows if k not in passed}
    if not passed:
        return {"winner": None, "rejected": rejected, "reason": "no passing training result"}
    period = min(rows[k]["period_ps"] for k in passed)
    if any(
        not isfinite(rows[k][m]) or rows[k][m] < 0
        for k in passed
        for m in ("period_ps", "time_margin_ps", "voltage_margin_v")
    ):
        raise ValueError("invalid period or training margin")
    fastest = [k for k in passed if rows[k]["period_ps"] == period]
    cutoff = max(rows[k]["time_margin_ps"] for k in fastest) - step_ps
    choices = [k for k in fastest if rows[k]["time_margin_ps"] >= cutoff]
    costs = {k: dict(rows[k]["physical"]) for k in choices}
    if len({rows[k]["stop_ps"] for k in choices}) == 1:
        for k in choices:
            costs[k]["pj_per_launch"] = rows[k]["pj_per_launch"]
    if any(not isfinite(v) or v < 0 for row in costs.values() for v in row.values()):
        raise ValueError("invalid physical or energy measurement")
    penalty = {k: {} for k in choices}
    for metric in costs[choices[0]]:
        values = [costs[k][metric] for k in choices]
        # Normalizing by the largest observed value keeps a metric with a
        # zero best case finite, and an invariant metric contributes zero.
        lo, hi = min(values), max(values)
        for k in choices:
            penalty[k][metric] = round((costs[k][metric] - lo) / hi, 9) if hi else 0.0
    winner = min(
        choices,
        key=lambda k: (max(penalty[k].values()), sum(penalty[k].values()), -rows[k]["voltage_margin_v"], k),
    )
    for k in passed:
        if k not in fastest:
            rejected[k] = "slower_period"
        elif k not in choices:
            rejected[k] = "insufficient_relative_margin"
        elif k != winner:
            rejected[k] = "higher_penalty_or_tiebreak"
    return {
        "winner": winner,
        "period_ps": period,
        "minimum_time_margin_ps": round(cutoff, 5),
        "penalties": penalty,
        "rejected": rejected,
    }


def compare(lower, vectors, candidates):
    """Accept only matching training runs. A fixed-delay evaluation is ineligible."""
    candidates = list(candidates)
    if len({frozen is None for _, _, _, frozen in candidates}) > 1:
        raise ValueError("read policies differ across candidates")
    shared, rows = None, {}
    for name, folder, report, frozen in candidates:
        if not name.strip() or name in rows:
            raise ValueError(f"empty or duplicate candidate {name}")
        facts, rows[name] = measure(lower, vectors, folder, report, frozen=frozen)
        if shared is not None and facts != shared:
            raise ValueError(f"candidate {name} uses different circuit, corner or simulator settings")
        shared = facts
    if not rows:
        raise ValueError("no routed training records")
    rule = "quantized" if all(c[3] is not None for c in candidates) else "continuous"
    return {
        "objective": OBJECTIVE,
        "read_policy": rule,
        "shared": shared,
        "candidates": rows,
        "selection": select(rows, shared["step_ps"]),
    }
