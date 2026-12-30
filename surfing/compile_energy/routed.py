"""Select an audited layout using matched training bursts, then run one locked test."""

from argparse import ArgumentParser
from pathlib import Path
import json
import math

from surfing.compile import check, emit
from surfing.compile_route import ranking, route
from surfing.extracted.run import simulate, stage
from surfing.wires.report import digest


def circuit(lower, vectors, folder, report):
    """Rebuild the training circuit or bind new words to its exact hardware and clocks."""
    src = report["source"]
    period = src["period_ps"]
    tail = (src["stop_ps"] - src["rise_ps"]) // period - len(src["words"]) + 1
    family = report["profile"]
    d = emit.design(ranking.read(lower), emit.vectors(vectors), report["corner"],
                    period=period, high_ps=src.get("high_ps"), tail_cycles=tail,
                    offset_ps=report["data_offset_ps"], step=report["step_ps"],
                    weak=family == "weak", folded=family != "tight")
    return emit.layout(d, route=folder)


def inspect(lower, train, folder, work, read_ps):
    """Verify graph, SPEF, geometry, model files and the original integrated current."""
    path = work/"results.json"
    shared, row = ranking.measure(lower, train, folder, path)
    report = ranking.read(path)
    d = circuit(lower, train, folder, report)
    if json.loads(json.dumps(check.measure(d, work))) != report:
        raise ValueError("training trace does not reproduce the saved result")
    profile = shared.pop("profile")
    models = shared["models"].copy()
    logic = models.pop(f"{profile}.spice")
    shared.update(models=models, source=report["source"], offset_ps=report["data_offset_ps"])
    row.update(profile=profile, cells_sha256=shared.pop("cells_sha256"),
               logic_sha256=logic, deck_sha256=report["deck_sha256"],
               samples_sha256=report["samples_sha256"], trace_sha256=digest(work/"trace.raw"))
    row["physical"]["cell_um2"] = ranking.read(folder/"audit.json")["cell_area_um2"]
    if read_ps is not None and row["verdict"] == "pass":
        fixed = check.measure(d, work, read_ps)
        row.update(read_ps=read_ps, verdict=fixed["verdict"], errors=fixed["errors"])
        if fixed["errors"]:
            row.pop("read_reserve_ps")
            row.pop("time_margin_ps")
        else:
            reserve = min(fixed["q"]["margin_ps"]) - check.GUARD_PS
            row.update(read_reserve_ps=reserve, time_margin_ps=min(
                reserve, row["gate_margin_ps"], fixed["launch"]["min_setup_ps"],
                fixed["launch"]["min_hold_ps"]))
    return shared, row


def compare(lower, train, candidates, read_ps=None):
    """Only cell geometry and its signal routing can vary across profiles."""
    if read_ps is not None and (not math.isfinite(read_ps) or read_ps <= check.GUARD_PS):
        raise ValueError("invalid fixed read delay")
    shared, rows = None, {}
    for folder, work in candidates:
        facts, item = inspect(lower, train, folder, work, read_ps)
        if shared is not None and shared != facts:
            raise ValueError("graph, training burst, clocks, common models or tools differ")
        key = item["profile"]
        if key in rows:
            raise ValueError("supply one routed candidate per profile")
        rows[key] = item
        shared = facts
    if len(rows) < 2:
        raise ValueError("need two or more routed profiles")
    return dict(shared=shared, candidates=rows, fixed_read_ps=read_ps, objective=ranking.OBJECTIVE,
                selection=ranking.select(rows, shared["step_ps"]))


def search(lower, train, candidates, out, *, read_ps=None, holdout=None):
    """Write the decision before opening holdout inputs. A failure ends the experiment."""
    candidates = list(candidates)
    ledger = compare(lower, train, candidates, read_ps)
    out.mkdir(parents=True)
    route.write(out/"selection.json", ledger)
    key = ledger["selection"]["winner"]
    if key is None:
        return False
    selected = ledger["candidates"][key]
    print(key, selected["read_ps"], "ps", selected["pj_per_launch"], "pJ/training launch")
    if holdout is None:
        return True
    if {x for x, _ in emit.vectors(train)} & {x for x, _ in emit.vectors(holdout)}:
        raise ValueError("training and holdout words overlap")
    folder, work = dict(zip(ledger["candidates"], candidates, strict=True))[key]
    if (digest(work/"results.json") != selected["training_sha256"]
            or digest(work/"trace.raw") != selected["trace_sha256"]
            or digest(train) != ledger["shared"]["vectors_sha256"]):
        raise ValueError("training data changed after selection")
    if digest(folder/"audit.json") != selected["audit_sha256"]:
        raise ValueError("route changed after selection")
    route.check_hardware(folder, lower, holdout, folded=key != "tight", weak=key == "weak")
    report = ranking.read(work/"results.json")
    d = circuit(lower, holdout, folder, report)
    dest = out/"holdout"
    stage(d, dest)
    files = {p.name: digest(p) for p in dest.glob("*.spice")}
    if files != report["includes_sha256"]:
        raise ValueError("device models changed after training")
    simulate(dest)
    result = check.measure(d, dest, selected["read_ps"])
    route.write(dest/"results.json", result)
    print(result["verdict"], result["errors"], result["energy_pj"], "pJ/holdout burst")
    return result["verdict"] == "pass"


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("train", type=Path)
    p.add_argument("--candidate", action="append", nargs=2, type=Path,
                   metavar=("ROUTE", "TRAINING_RUN"), required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--read", type=float, help="require a specified common read in ps")
    p.add_argument("--holdout", type=Path, help="run one independent test after selection")
    args = p.parse_args()
    passed = search(args.graph, args.train, args.candidate, args.out,
                    read_ps=args.read, holdout=args.holdout)
    raise SystemExit(int(not passed))
