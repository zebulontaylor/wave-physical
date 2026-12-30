"""Compare the four-product pulse circuits at one launch rate, with fixed reads."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.compile import area, check, emit, fast_select
from surfing.compile.fast_compact import compact
from surfing.compile.fast_search import candidate, metrics, repair, save, simulate_deck
from surfing.compile_energy.intervals import record
from surfing.compile_route import route

HERE = Path(__file__).resolve().parent
GRAPH = HERE.parent / "compile_route/evidence/partition/dot4_wave.json"
TRAIN = HERE / "dot4_wave.hex"
TEST = HERE / "dot4_wave_holdout.hex"
CARRY = HERE / "fast/carry.hex"
FRESH = HERE / "fast/fresh.hex"
REFERENCE = {"folded": HERE.parent / "compile_tx2/evidence/tt720.json",
             "weak": HERE.parent / "compile_energy/evidence/weak_dot_train.json"}


def read(path):
    return json.loads(path.read_text())


def stimuli():
    """Check both packed input buses independently of graph evaluation."""
    bursts = {role: emit.vectors(path) for role, path in
              (("train", TRAIN), ("holdout", TEST), ("carry", CARRY), ("fresh", FRESH))}
    if [len(rows) for rows in bursts.values()] != [6, 6, 8, 12]:
        raise ValueError("unexpected dot burst lengths")
    seen = set()
    for rows in bursts.values():
        if any(word in seen for word, _ in rows):
            raise ValueError("dot bursts share an input")
        for word, expected in rows:
            if sum((word >> i & 15)*(word >> (16+i) & 15) for i in range(0, 16, 4)) != expected:
                raise ValueError("invalid dot reference")
        seen.update(word for word, _ in rows)
    return bursts


def circuits():
    base = read(GRAPH)
    small, removed = compact(base)
    for kind, g, options in (
            ("folded", base, {}), ("weak", base, {"weak": True}),
            ("select", base, {"selection": fast_select.select(base, "off")}),
            ("compact", small, {"selection": fast_select.select(small, "off")})):
        yield kind, g, options, removed if kind == "compact" else []


def validate(d, result, read_ps):
    meta = emit.metadata(d)
    meta.pop("pins")
    for key, value in meta.items():
        if result[key] != value:
            raise ValueError(f"changed {key} in dot comparison")
    for name, body in d["cell_files"].items():
        if result["includes_sha256"][name] != sha256(body.encode()).hexdigest():
            raise ValueError(f"different {name} in dot comparison")
    if result["read_ps"] != result["q"]["read_ps"] or result["q"]["fixed"] != (read_ps is not None):
        raise ValueError("changed read policy")
    if read_ps is not None and result["read_ps"] != read_ps:
        raise ValueError("changed read delay")


def require_pass(d, result):
    if (result["read_ps"] is None or result["verdict"] != "pass" or result["errors"]
            or min(result["q"]["margin_ps"]) < check.GUARD_PS
            or [int(s["high"], 16) for s in result["q"]["samples"]] != d["expected"]):
        raise ValueError("unqualified dot")


def rejected(result):
    """Keep the first short pulse and its receiver failure, without quoting a rate."""
    if (result["verdict"] != "fail" or result["errors"] != {"driver": 1, "receiver": 1, "q": 1}
            or result["read_ps"] is not None or result["q"]["common_q_bands_ps"]):
        raise ValueError("unexpected outcome for the unrepaired placement")
    first = {role: {key: witness[key] for key in ("pin", "reason", "pair", "expected")}
             for role, witness in result["first"].items()}
    return dict(verdict=result["verdict"], launches=len(result["expected"]),
                deck_sha256=result["deck_sha256"], samples=result["samples"],
                samples_sha256=result["samples_sha256"], errors=result["errors"],
                first=first, q=result["q"])


def compare(work, *, measure_only=False):
    """Train on the nominal burst or on carry words for the placement RC study."""
    bursts = stimuli()
    results = {}
    variants = list(circuits())
    restored = ()
    with TemporaryDirectory() as tmp:
        for kind, graph, options, removed in variants:
            lower, place = Path(tmp)/(kind+".json"), Path(tmp)/kind
            save(lower, graph)
            route.prepare(place, lower, TRAIN, **options)
            inv = area.inventory(graph, **options)
            pre = read(place/"preflight.json")
            if inv["counts"] != pre["counts"] or inv["cell_area_um2"] != pre["cell_area_um2"]:
                raise ValueError("placed masters differ from the inventory")
            core = pre["placed_core_area_um2"]
            results[kind] = dict(instances=inv["instances"], gates=inv["gates"],
                                 graph_sha256=inv["graph_sha256"], counts=inv["counts"],
                                 removed_relays=len(removed), area_um2=inv["area_um2"],
                                 placement_sha256=pre["sha256"]["placement.tcl"])
            if kind == "repaired":
                results[kind]["restored_gates"] = list(restored)
            cohorts = {}
            if kind != "repaired":
                cohorts["default"] = ["train", "holdout"]
                if kind in ("weak", "compact"):
                    cohorts["default"].append("carry")
            if kind in ("weak", "repaired"):
                cohorts["placement"] = ["calibration", "fresh"]
            if kind == "compact":
                cohorts["placement"] = ["rejected"]

            for model, roles in cohorts.items():
                tests = results[kind][model] = {}
                read_ps = None
                for role in roles:
                    rows = bursts["carry" if role in ("calibration", "rejected") else role]
                    d = emit.layout(emit.design(graph, rows, period=720, **options),
                                    placement=place if model == "placement" else None)
                    dest = work/kind/model/role
                    if role == "train" and kind in REFERENCE:
                        result = read(REFERENCE[kind])
                    elif measure_only:
                        result = check.measure(d, dest, read_ps)
                        if json.loads(json.dumps(result)) != read(dest/"results.json"):
                            raise ValueError(f"different measurement in {dest}")
                    else:
                        result = simulate_deck(d, dest, read_ps)
                    validate(d, result, read_ps)
                    if role == "rejected":
                        tests[role] = rejected(result)
                        fixed = repair(candidate(graph, removed, "off"), result)
                        if not fixed or fixed.restored != (274, 275) or fixed.protected:
                            raise ValueError("unexpected repair for the placement fault")
                        restored = fixed.restored
                        variants.append(("repaired", graph, {"selection": fixed.selection}, removed))
                        continue
                    require_pass(d, result)
                    if read_ps is None:
                        read_ps = result["read_ps"]
                        includes = result["includes_sha256"]
                        tests["training_samples_sha256"] = result["samples_sha256"]
                        tests["training_deck_sha256"] = result["deck_sha256"]
                        tests["training_read_ps"] = read_ps
                        continue
                    if includes != result["includes_sha256"]:
                        raise ValueError("device models changed after training")
                    energy = record(dest)
                    row = metrics(result, inv, energy["occupied_pj"], core)
                    row.update(deck_sha256=result["deck_sha256"], samples_sha256=result["samples_sha256"],
                               occupied_pj=energy["occupied_pj"], cycles_pj=energy["cycles_pj"],
                               occupied_start=energy["occupied_start"], minimum_ps=result["inputs_at_half_supply"])
                    tests[role] = row
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="directory for SPICE simulations and comparison.json")
    parser.add_argument("--measure-only", action="store_true", help="verify previously simulated samples")
    args = parser.parse_args()
    save(args.work/"comparison.json", compare(args.work, measure_only=args.measure_only))
    print(args.work/"comparison.json")
