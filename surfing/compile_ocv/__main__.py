"""Stress a fixed coupled surfing route and read without retuning to the holdout."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from surfing.compile import check, emit
from surfing.local_ocv.run import probe, save, simulate_sample
from surfing.power_opt.clock import supply
from surfing.tile.trace import read_raw
from . import design, registered, settings, split, stresses


def observe(d, dest, read, review):
    diag = {}
    r = registered.measure(d, dest) if "cycles" in d else check.measure(d, dest, read, diag)
    report = dest/"results.json"
    if review and report.exists():
        if json.loads(report.read_bytes()) != json.loads(json.dumps(r)):
            raise ValueError(f"measurements changed at {dest}")
    else:
        save(report, r)
    save(dest/"diagnostics.json", dict(diag, samples_sha256=r["samples_sha256"]))
    t, signals = read_raw(dest/"trace.raw", r["source"]["stop_ps"])
    core, qual = r.get("core", r), r["quality"]
    row = {k: r[k] for k in ("deck_sha256", "samples_sha256", "samples", "verdict", "errors",
                             "energy_pj")}
    row.update(supply(r, t, signals["i(vdd)"]))
    row.update(first={k: dict(pin=v["pin"], reason=v["reason"]) for k, v in r["first"].items()},
               setup_hold_ps=[core["launch"].get(k) for k in ("min_setup_ps", "min_hold_ps")],
               overlap_gap_ps={k: v["ps"] for k, v in core["inputs_at_half_supply"].items()},
               timing_peak=qual["timing"]["min_peak"], timing_width_ps=qual["timing"]["width_ps"],
               logic_reset=qual["logic_inputs"]["max_reset"])
    if "cycles" in d:
        row.update(registered.margins(r))
    else:
        q = r["q"]
        row.update(joint_low_ps={k: diag[k]["joint_low"]["ps"] for k in diag if "joint_low" in diag[k]},
                   q_margin_ps=q.get("margin_ps"), q_failure=q.get("failure"),
                   q_bad_bits=sum(s["bad_bits"] for s in q["samples"]) if "samples" in q else None)
    missed = {k: v["missed"][0] for k, v in diag.items() if v.get("missed")}
    if missed:
        row["first_missed_reset"] = missed
    # Preserve incomplete counts and extrema even when a different guard failed first.
    row["quality"] = {k: [v["observed_rises"], v["expected_rises"], v["incomplete_groups"],
                          v["min_peak"] and v["min_peak"]["volts"],
                          v["max_reset"] and v["max_reset"]["volts"]] for k, v in qual.items()}
    return row, r


def passed(row):
    return row["verdict"] == "pass" and not row["errors"] and row.get("launch_reserve_met", True)


def run(graph, words, route, frozen, out, seeds, mv, review, balance=False):
    if not review and out.exists() and any(out.iterdir()):
        raise ValueError("use a new output directory or --measure-only")
    cases = list(stresses(seeds, mv))
    if not cases:
        raise ValueError("no stress cases")
    cfg = settings(frozen)
    ref = next(iter(cfg.values()))
    if balance and "cycles" not in ref:
        raise ValueError("the extra launch reserve applies only to registered circuits")
    circuits = {high: design(graph, words, route, frozen["profile"], row, out/"probe")
                for high, row in cfg.items()}
    d = next(iter(circuits.values()))
    table = probe(d, out/"probe")
    for k in ("models.spice", "and.spice"):
        if sha256((out/"probe"/k).read_bytes()).hexdigest() != ref["includes_sha256"][k]:
            raise ValueError(f"{k} differs from frozen deck")
    result = dict(name=d["name"], profile=d["profile"], graph_sha256=ref["graph_sha256"],
                  route=d["annotation"]["route"], spef_sha256=d["annotation"]["spef_sha256"],
                  coupling_caps=d["annotation"]["coupling_caps"],
                  corner=d["corner"], supply_v=d["supply_v"], temperature_c=d["temperature_c"],
                  step_ps=d["step_ps"], period_ps=d["source"]["period_ps"],
                  data_offset_ps=d["data_offset_ps"], words=d["source"]["words"],
                  read_ps=ref["read_ps"], guard_ps=check.GUARD_PS,
                  nominal={h: {k: r[k] for k in ("deck_sha256", "samples_sha256", "verdict",
                                                "errors", "energy_pj")} for h, r in cfg.items()},
                  trials={})
    if "cycles" in d:
        result["registered"] = registered.metadata(d)
        if balance:
            result["registered"]["launch_reserve_ps"] = 2*d["step_ps"]
            result["nominal"][d["high_ps"]]["launch_reserve_met"] = registered.reserve(ref)
    for label, seed, shift in cases:
        shifts = split(d["physical_kinds"], shift) if shift else None
        trial = dict(seed=seed, data_mv=shift, timing_mv=-shift, widths_ps={})
        for high, base in circuits.items():
            dest = out/f"{label}_h{high}"
            sample = simulate_sample(base, table, seed, dest, review, threshold_mv=shifts)
            row, raw = observe(sample, dest, ref["read_ps"], review)
            if balance:
                row["launch_reserve_met"] = registered.reserve(raw)
            if any(raw["includes_sha256"][k] != ref["includes_sha256"][k]
                   for k in ("models.spice", "and.spice")):
                raise ValueError(f"different shared models at {dest}")
            ann = raw["annotation"]
            coverage = {k: v for k, v in raw["coverage"].items() if k != "observed_patterns"}
            inventory = dict(ngspice=raw["ngspice"], model_pins_sha256=ann["model_pins_sha256"],
                             devices=ann["devices"], bins=ann["bins"], cells=raw["cells"],
                             parameter_count=ann["readback"]["parameters"], coverage=coverage)
            if inventory != result.setdefault("inventory", inventory):
                raise ValueError("different simulator, model pins, cells or coverage")
            model = dict(local_sha256=raw["includes_sha256"]["local.spice"],
                         readback_sha256=ann["readback"]["sha256"])
            if model != trial.setdefault("model", model):
                raise ValueError("paired runs use different device parameters")
            trial["widths_ps"][high] = row
            print(label, high, row["verdict"], dict(row["errors"]), row["energy_pj"], "pJ",
                  "launch reserve missed" if balance and not row["launch_reserve_met"] else "",
                  flush=True)
        result["trials"][label] = trial
    result["passed"] = {h: passed(r) and all(passed(t["widths_ps"][h])
                                               for t in result["trials"].values())
                        for h, r in result["nominal"].items()}
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("vectors", type=Path, nargs="?",
                   help="holdout hex, required when --frozen lacks expected output words")
    p.add_argument("--route", type=Path, required=True)
    p.add_argument("--frozen", type=Path, required=True,
                   help="a coupled fixed-read results.json or a routed power_opt archive")
    p.add_argument("--out", type=Path, required=True, help="new scratch directory")
    p.add_argument("--seeds", type=int, nargs="*", default=[1],
                   help="independent mismatch seeds, 0 for nominal cards, empty for split only")
    p.add_argument("--split-mv", type=int, default=25,
                   help="also apply opposite NMOS/PMOS Vth0 shifts in both directions, 0 disables")
    p.add_argument("--balance", action="store_true",
                   help="also require compile_io's two-step input timing reserve")
    p.add_argument("--measure-only", action="store_true", help="remeasure existing transients")
    a = p.parse_args()
    os.nice(max(0, 15-os.nice(0)))
    frozen = a.frozen.read_bytes()
    archive = json.loads(frozen)
    if not a.vectors and "expected" not in archive:
        p.error("supply holdout hex for a power_opt archive")
    words = emit.vectors(a.vectors) if a.vectors else list(zip(
        archive["source"]["words"], archive["expected"], strict=True))[:archive.get("useful")]
    result = run(json.loads(a.graph.read_bytes()), words, a.route, archive,
                 a.out, a.seeds, a.split_mv, a.measure_only, a.balance)
    result["frozen_sha256"] = sha256(frozen).hexdigest()
    path = a.out/"summary.json"
    if a.measure_only and path.exists():
        if json.loads(path.read_bytes()) != json.loads(json.dumps(result)):
            raise ValueError("remeasurement differs from summary.json")
    else:
        save(path, result)
    print(result["passed"], path)
    return int(not all(result["passed"].values()))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, EOFError, KeyError, ValueError, TypeError, RuntimeError,
            subprocess.CalledProcessError) as err:
        print(f"ERROR {err}", file=sys.stderr)
        raise SystemExit(2) from err
