"""Publish a qualified shared-input tile or check its archived measurements offline."""

import argparse
from hashlib import sha256
import json
from math import ceil, isclose, isfinite
from pathlib import Path
import re
import tarfile
from tempfile import TemporaryDirectory

from surfing.wires.report import digest

from . import evidence, pulse_schedule, tile_map, tile_vectors


FOLDER = Path(__file__).with_name("evidence")
ARCHIVE = FOLDER / "tile_lean2.tar.xz"
REPORT = FOLDER / "tile.json"
NAME = "Single rail · Lean 2-bank tile"
SPLIT_ARCHIVE = FOLDER / "tile_split.tar.xz"
SPLIT_REPORT = FOLDER / "tile_split.json"
SPLIT_NAME = "Single rail · Split 2-bank tile"
ARRAY = Path(__file__).resolve().parents[3] / "wave-array"
ROLES = ("training", "fresh", "challenge", "holdout")
CAPS_FF = dict(D=1.4, E=1.4, FAST=3.4)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def check_route(archive):
    """Rebuild the shared mapping and audit the archived layout without a timing trial."""
    dot, counts = {
        ARCHIVE: (tile_map.ARCHIVE, [64, 40]),
        SPLIT_ARCHIVE: (FOLDER / "carry5.tar.xz", [60, 40]),
    }[archive]
    with TemporaryDirectory() as tmp, tarfile.open(archive) as bundle:
        variant = Path(tmp) / "tile"
        bundle.extractall(variant, filter="data")
        route, parts = evidence.inventory(variant)
        design = json.loads((variant / "design.json").read_text())
        _require(design == tile_map.compile_tile(Path(tmp) / "expected", dot),
                 "tile mapping differs from the source dot")
        banks = design["banks"]
        _require([bank["relays"] for bank in banks] == counts
                 and parts["pulse"]["cells"] == sum(counts)
                 and route["coupling_ff"] > 0, "expected a clean coupled tile route")
        return route, parts, banks


def _route(circuit):
    """Check the shared routing and bind the proof to the same mapped gates."""
    archive = SPLIT_ARCHIVE if circuit["name"] == SPLIT_NAME else ARCHIVE
    _require(circuit["archive"] == archive.name and circuit["archive_sha256"] == digest(archive),
             "tile archive changed")
    route, parts, banks = check_route(archive)
    _require(circuit["route"] == route and circuit["parts"] == parts and circuit["banks"] == banks
             and circuit["input_bits"] == 64 and circuit["output_bits"] == 40 and circuit["dots"] == 4,
             "tile report differs from the archived route")
    proof = circuit["proof"]
    hashes = proof["sha256"]
    _require(proof["verdict"] == "pass" and proof["reference"] == "tiledcompact_wave"
             and proof["relay_model"] == "X = D" and proof["inputs"] == 64
             and proof["outputs"] == 40 and proof["dots"] == 4
             and proof["words"] == dict(directed=133, random=10000, seed=15)
             and hashes["mapped.v"] == route["sha256"]["mapped.v"]
             and all(re.fullmatch("[0-9a-f]{64}", value) for value in hashes.values()),
             "incomplete or stale arithmetic proof")
    for name in ("rtl/dot4.sv", "rtl/dot4compact.sv", "rtl/tiledcompact.sv", "formal/compact.py"):
        path = ARRAY / name
        _require(hashes[path.name] == digest(path), f"proof input changed: {name}")


def _timing(circuit):
    schedule, static = circuit["schedule"], circuit["static"]
    period, guard = schedule["period_ps"], schedule["guard_ps"]
    _require(type(period) is int and period > 0 and isfinite(guard) and guard >= 30
             and all(len(schedule[key]) == 2 for key in ("phases_ps", "eval_ps", "widths_ps", "stages"))
             and circuit["data_slew_ps"] == 30 and circuit["phase_slew_ps"] == 40
             and circuit["output_load_ff"] == 6,
             "invalid tile timing")
    for phase, start, width, stage in zip(schedule["phases_ps"], schedule["eval_ps"],
                                          schedule["widths_ps"], schedule["stages"], strict=True):
        _require(0 <= phase < start and 40 < schedule["eval_width_ps"] < period - 40
                 and 40 < width < period - 40 and start + schedule["eval_width_ps"] < phase + width
                 and stage["advance_ps"] == start - phase, "inconsistent FAST and E schedule")
    calibration = schedule.get("calibration", {})
    _require(calibration.get("route_sha256", circuit["route"]["sha256"]) == circuit["route"]["sha256"]
             and "holdout" not in calibration.get("traces", {}), "invalid calibration source")
    # Recompute the static period from the saved OpenSTA windows independently
    # of the transient schedule. The latter must pass all four bursts.
    estimate = pulse_schedule.choose(static["stages"], guard_ps=30, eval_width_ps=190, advance_ps=85)
    _require(static == dict(estimate, estimated_pin_caps_ff=CAPS_FF),
             "inconsistent static timing estimate")


def _vcs(logs):
    """Verify the settled arithmetic regression against its staged inputs and logs."""
    from runpy import run_path

    summary = (logs / "summary.log").read_text().splitlines()
    simulation = (logs / "simulation.log").read_text().splitlines()
    success = "PASS single_rail_tile_tb (10160 launches)"
    version = "Y-2026.03_Full64"
    _require(success in summary and success in simulation
             and f"VCS {version}  top single_rail_tile_tb" in summary
             and "Regression exit code 0" in summary
             and "Log transfer exit code 0, validation exit code 0" in summary
             and f"Compiler version = VCS {version}" in (logs / "version.log").read_text().splitlines(),
             "incomplete VCS arithmetic regression")
    hashes = {}
    for manifest in ("inputs.sha256", "checks.sha256"):
        for row in (logs / manifest).read_text().splitlines():
            value, name = row.split()
            path = logs / Path(name).name
            _require(value == digest(path), f"changed VCS input: {name}")
            hashes[path.name] = value
    vectors = run_path(str(ARRAY / "surfing/single_rail/prepare.py"))["vectors"]()
    _require((logs / "vectors.hex").read_text() == vectors, "VCS operands differ from the tile bursts")
    for name in ("summary.log", "simulation.log", "version.log", "inputs.sha256", "checks.sha256"):
        hashes[name] = digest(logs / name)
    return dict(verdict="pass", version=version, relay_model="X = D", launches=10160,
                bursts=32, walking=128, random=10000, seed=15, sha256=hashes)


def _check_vcs(circuit):
    vcs, proof = circuit["vcs"], circuit["proof"]
    hashes = vcs["sha256"]
    _require(vcs["verdict"] == "pass" and vcs["version"] == "Y-2026.03_Full64"
             and vcs["relay_model"] == "X = D" and vcs["seed"] == 15 and vcs["launches"] == 10160
             and vcs["bursts"] == 32 and vcs["walking"] == 128 and vcs["random"] == 10000
             and all(hashes[k] == proof["sha256"][k] for k in ("mapped.v", "collapsed.v", "small.lib"))
             and all(re.fullmatch("[0-9a-f]{64}", value) for value in hashes.values()),
             "stale or incomplete VCS arithmetic result")
    for name in ("rtl/dot4cut.sv", "rtl/tiled.sv", "surfing/single_rail/tile_tb.sv",
                 "surfing/single_rail/prepare.py"):
        path = ARRAY / name
        _require(hashes[path.name] == digest(path), f"VCS input changed: {name}")


def _burst(circuit, role, vectors):
    burst = circuit[role]
    period, guard = circuit["schedule"]["period_ps"], circuit["schedule"]["guard_ps"]
    read_ps = circuit["read_ps"]
    count = len(vectors)
    _require(burst["verdict"] == "pass" and not burst["errors"] and not burst["diagnostics"]
             and burst["launches"] == count and burst["samples"] > count
             and burst["period_ps"] == period and burst["guard_ps"] == guard
             and burst["corner"] == "tt" and burst["supply_v"] == 1.8
             and burst["temperature_c"] == 25 and burst["step_ps"] == 5
             and burst["area_um2"] == circuit["route"]["cell_area_um2"],
             f"failed or inconsistent {role} burst")
    expected = [sums for _, sums in vectors]
    _require(burst["input_words"] == [f"{word:016x}" for word, _ in vectors]
             and burst["expected_words"] == burst["observed_words"] == expected
             and burst["observed_packed"] == [f"{tile_vectors.tile(word):010x}" for word, _ in vectors],
             f"incorrect arithmetic in {role}")
    margins = burst["margin_ps"]
    _require(burst["fixed_read"] is (role != "training") and burst["read_ps"] == read_ps
             and isfinite(read_ps) and read_ps > 0 and burst["read_guard_ps"] == 20
             and len(margins) == 2 and all(isfinite(m) and m >= 20 for m in margins)
             and burst["min_margin_ps"] == min(margins), f"invalid read or output guard in {role}")
    if role == "training":
        _require(abs(margins[0] - margins[1]) <= .002, "training read is off center")
    _require(len(burst["stages"]) == 2, f"incomplete banks in {role}")
    for index, stage in enumerate(burst["stages"]):
        _require(stage["stage"] == index and stage["pulses"] == circuit["banks"][index]["relays"]
                 and isfinite(stage["min_d_margin_ps"]) and stage["min_d_margin_ps"] >= guard
                 and all(isfinite(stage[key]) and stage[key] > 0 for key in
                         ("max_x_delay_ps", "max_reset_delay_ps", "min_x_high_ps")),
                 f"invalid pulse or data guard in {role} bank {index}")
    rc = burst["interconnect"]
    _require(rc == circuit["training"]["interconnect"]
             and all(rc[key] > 0 for key in ("resistors", "ground_caps", "coupling_caps"))
             and isclose(rc["coupling_ff"], circuit["route"]["coupling_ff"], abs_tol=1e-3),
             f"inconsistent coupled RC in {role}")
    models = {"and.spice", "hd.spice", "models.spice", "pulse_relay.spice"}
    _require(burst["sha256"].keys() == models | {"run.sp"}
             and all(burst["sha256"][key] == circuit["training"]["sha256"][key] for key in models)
             and burst["ngspice"] == circuit["training"]["ngspice"]
             and re.fullmatch(r"ngspice-[\d.]+", burst["ngspice"])
             and all(re.fullmatch("[0-9a-f]{64}", value) for value in
                     (*burst["sha256"].values(), burst["samples_sha256"], burst["meta_sha256"])),
             f"missing or changed simulation inputs in {role}")
    occupied = ceil(read_ps / period)
    energy, power = burst["occupied_pj"], burst["occupied_mw"]
    _require(burst["occupied_start"] == burst["words_in_flight"] == occupied < count
             and burst["occupied_periods"] == count - occupied
             and 0 < energy <= burst["energy_pj"] and isfinite(burst["energy_pj"])
             and 0 < power and isclose(power, 1000 * energy / period, abs_tol=1e-6)
             and burst["energy_fj_per_word"] == round(1000 * burst["energy_pj"] / count, 6),
             f"invalid occupied energy or power in {role}")


def validate(circuit):
    """Check the saved operating point without running a simulator or fetching models."""
    try:
        _require(circuit["name"] in (NAME, SPLIT_NAME) and circuit["verdict"] == "pass", "unqualified tile")
        _route(circuit)
        _check_vcs(circuit)
        _timing(circuit)
        vectors = tile_vectors.stimuli()
        for role in ROLES:
            _burst(circuit, role, vectors[role])
        bursts = [circuit[role] for role in ROLES]
        _require(len({b["samples_sha256"] for b in bursts}) == len({b["sha256"]["run.sp"] for b in bursts})
                 == len(ROLES), "reused tile trace or deck")
        period, route = circuit["schedule"]["period_ps"], circuit["route"]
        _require(circuit["min_margin_ps"] == min(b["min_margin_ps"] for b in bursts)
                 and circuit["min_d_margin_ps"] == min(s["min_d_margin_ps"] for b in bursts
                                                        for s in b["stages"])
                 and circuit["gtiles_s"] == 1000 / period
                 and circuit["gtiles_s_mm2"] == 1e9 / (route["core_area_um2"] * period)
                 and circuit["gtiles_s_mm2_cell"] == 1e9 / (route["cell_area_um2"] * period),
                 "incorrect tile margins or density")
        _require(circuit["manifest_sha256"] == _hash({k: v for k, v in circuit.items()
                                                       if k != "manifest_sha256"}),
                 "changed tile measurement or provenance")
    except (KeyError, TypeError, IndexError) as error:
        raise ValueError("incomplete tile evidence") from error


def read(path=REPORT):
    circuit = json.loads(Path(path).read_text())
    validate(circuit)
    return circuit


def _measurements(circuit, trial, role):
    """Retain the physical words and simulator provenance alongside each burst."""
    folder, burst = trial / role, circuit[role]
    meta = json.loads((folder / "meta.json").read_text())
    _require(all(meta[key] == circuit[key] for key in ("data_slew_ps", "phase_slew_ps", "output_load_ff"))
             and meta["route_sha256"] == circuit["route"]["sha256"],
             f"changed simulation conditions in {role}")
    with (folder / "trace.raw").open("rb") as stream:
        version = re.search(rb"ngspice-[\d.]+", stream.read(512))
    _require(version is not None, f"missing ngspice version in {role}")
    burst.update(input_words=[f"{word:016x}" for word in meta["words"]],
                 observed_packed=[f"{sum(value << (10*i) for i, value in enumerate(row)):010x}"
                                  for row in burst["observed_words"]],
                 ngspice=version[0].decode(), occupied_periods=burst["launches"] - burst["occupied_start"],
                 meta_sha256=digest(folder / "meta.json"))


def publish(variant, trial, proof, static, vcs, out=None, *, split=False):
    """Rebuild each deck and remeasure each native trace before recording the tile."""
    from . import tile_run, tile_verify

    circuit = tile_run.read(trial / "results.json")
    _require(circuit["verdict"] == "pass", "only qualified trials can be published")
    design = tile_run.read(variant / "design.json")
    summary = tile_run.read(proof / "summary.json")
    tile_verify.validate(proof, summary, design)
    regression = _vcs(vcs)
    estimate = tile_run.read(static)
    estimate.setdefault("estimated_pin_caps_ff", CAPS_FF)
    circuit = tile_run.run(variant, trial, circuit["schedule"], measure_only=True)
    name, archive = (SPLIT_NAME, SPLIT_ARCHIVE) if split else (NAME, ARCHIVE)
    circuit.update(name=name, archive=archive.name, archive_sha256=digest(archive),
                   input_bits=64, output_bits=40, dots=4, proof=summary, vcs=regression,
                   static=estimate,
                   data_slew_ps=30, phase_slew_ps=40, output_load_ff=6,
                   read_ps=circuit["training"]["read_ps"])
    for role in ROLES:
        _measurements(circuit, trial, role)
    bursts = [circuit[role] for role in ROLES]
    circuit["min_margin_ps"] = min(b["min_margin_ps"] for b in bursts)
    circuit["min_d_margin_ps"] = min(s["min_d_margin_ps"] for b in bursts for s in b["stages"])
    circuit["manifest_sha256"] = _hash(circuit)
    validate(circuit)
    if out is None:
        out = SPLIT_REPORT if split else REPORT
    with out.open("x") as stream:
        json.dump(circuit, stream, indent=2, sort_keys=True)
        stream.write("\n")
    return circuit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", nargs="?", type=Path)
    parser.add_argument("trial", nargs="?", type=Path)
    parser.add_argument("--proof", type=Path, help="tile_verify output directory")
    parser.add_argument("--vcs", type=Path, help="CAE wave-surfing-single-rail run directory")
    parser.add_argument("--static", type=Path, help="OpenSTA estimate, defaults to VARIANT/static.json")
    parser.add_argument("--split", action="store_true", help="use the split-carry tile instead of lean2")
    parser.add_argument("--out", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="check the saved report and route archive")
    mode.add_argument("--check-route", action="store_true", help="audit only the route archive")
    args = parser.parse_args()
    if args.check_route:
        archive = SPLIT_ARCHIVE if args.split else ARCHIVE
        route, _, banks = check_route(archive)
        print(f"{archive.name}, {route['cells']} cells, {route['nets']} nets, "
              f"relays per bank {[bank['relays'] for bank in banks]}")
        return
    if args.check:
        circuit = read(args.out or (SPLIT_REPORT if args.split else REPORT))
        if args.split and circuit["name"] != SPLIT_NAME:
            parser.error("--split requires a split-carry tile report")
    else:
        if not (args.variant and args.trial and args.proof and args.vcs):
            parser.error("publication requires VARIANT TRIAL --proof DIR --vcs DIR")
        circuit = publish(args.variant, args.trial, args.proof,
                          args.static or args.variant / "static.json", args.vcs, args.out, split=args.split)
    print(f"{circuit['name']} at {circuit['schedule']['period_ps']} ps, "
          f"read {circuit['read_ps']} ps, {circuit['gtiles_s_mm2_cell']:.2f} Gtiles/s/mm² of cells")


if __name__ == "__main__":
    main()
