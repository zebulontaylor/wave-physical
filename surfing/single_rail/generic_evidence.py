"""Audit saved generic compiler benchmarks and their routed single-rail circuits."""

import argparse
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from math import ceil, isclose, isfinite
from pathlib import Path
import re
import tarfile
from tempfile import TemporaryDirectory

from surfing.reference import hd
from surfing.wires.report import digest

from . import (evidence, fit_banks, generic, generic_arithmetic, generic_bench, generic_frontend, generic_proof,
               generic_transient, generic_tune, generic_vectors, map as mapper, qualification, route, spice)


FOLDER = Path(__file__).with_name("evidence") / "generic"
KERNELS = generic_bench.KERNELS
_prepare_spec = spec_from_file_location("vcs_prepare", KERNELS.parent / "generic/prepare.py")
vcs_prepare = module_from_spec(_prepare_spec)
_prepare_spec.loader.exec_module(vcs_prepare)
PROOF_INPUTS = {"design.json", "mapped.v", "interface.json", "collapsed.v", "small.lib",
                "reference.ys", "proved_rtl.json", "proof.ys", "ref.blif", "mapped.blif", "cec.log"}
ROUTE_INPUTS = set(evidence.MAPPING + evidence.AUDIT + evidence.DERIVED + evidence.PULSE)
ROUTE_INPUTS.update(("summary.json", "route.tcl", "route.log", "interface.json"))
MODELS = {"models.spice", "and.spice", "hd.spice", "pulse_relay.spice"}
CONDITIONS = dict(corner="tt", step_ps=5, supply_v=1.8, temperature_c=25, output_load_ff=6,
                  data_slew_ps=30, phase_slew_ps=40)
BURST_FIELDS = (*CONDITIONS, "sha256", "route_sha256", "route_summary_sha256", "interface_sha256")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _read(path):
    return json.loads(path.read_text())


def _hash(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _proof(candidate, top):
    """Check the proof's source, elaborated ports, emitted circuits and ABC result."""
    proof = _read(candidate / "proof.json")
    design = _read(candidate / "design.json")
    interface = _read(candidate / "interface.json")
    rtl = KERNELS / (top + ".sv")
    sources = proof["rtl_sha256"]
    _require(len(sources) == 1 and next(iter(sources.values())) == digest(rtl)
             and Path(next(iter(sources))).name == rtl.name, f"{top}: wrong RTL")
    ports = generic_frontend.interface(top, _read(candidate / "proved_rtl.json")["modules"][top])
    _require(all(interface[key] == value for key, value in ports.items())
             and all(design[key] == interface[key] for key in ("inputs", "outputs")),
             f"{top}: interface differs from the RTL")
    counts = generic_proof.check(design)
    _require(proof["method"] == "yosys-abc cec" and proof["top"] == top
             and proof["input_bits"] == len(ports["inputs"])
             and proof["output_bits"] == len(ports["outputs"]) and proof["relays"] == counts,
             f"{top}: incorrect proof coverage")
    hashes = proof["sha256"]
    required = PROOF_INPUTS | {f"stage{i}.v" for i in range(len(counts))} | {mapper.TT}
    if proof["lowering"] != "abc":
        required.update(("rtl.json", "logic.json", "arithmetic.json", "logic.blif"))
        if proof["input_bits"] <= 20:
            required.update(("miter.aig", "miter.aag", "exhaustive.log"))
            inputs = proof["input_bits"]
            header = (candidate / "miter.aag").read_text().splitlines()[0].split()
            gates = int(header[-1])
            _require(proof["exhaustive"] == dict(method="exhaustive AIG miter", inputs=inputs,
                                                 assignments=1 << inputs, and_gates=gates)
                     and header == ["aag", str(inputs + gates), str(inputs), "0", "1", str(gates)]
                     and (candidate / "exhaustive.log").read_text() == f"Equivalent on all {1 << inputs} assignments\n",
                     f"{top}: incomplete exhaustive proof")
    _require(required <= hashes.keys(), f"{top}: incomplete proof")
    for name, value in hashes.items():
        if name == mapper.TT:
            _require(design["sha256"][name] == value, f"{top}: wrong TT library")
        else:
            _require(Path(name).name == name and digest(candidate / name) == value,
                     f"{top}: changed proof input {name}")
    if proof["lowering"] != "abc":
        _require(_read(candidate / "rtl.json") == _read(candidate / "proved_rtl.json"),
                 f"{top}: arithmetic lowering used a different source")
        _require(proof["arithmetic"] == generic_arithmetic.prove(candidate, top),
                 f"{top}: arithmetic certificate differs")
    for name, text in generic_proof._netlists(design):
        _require((candidate / name).read_text() == text, f"{top}: changed {name}")
    _require((candidate / "collapsed.v").read_text() == generic_proof.collapsed(design, interface)
             and design["sha256"]["mapped.v"] == hashes["mapped.v"],
             f"{top}: missing or stale equivalence result")
    _equivalent(candidate / "cec.log")
    return dict(mapped_sha256=hashes["mapped.v"], proof_sha256=digest(candidate / "proof.json"),
                lowering=proof["lowering"], relays=counts)


def _equivalent(path):
    log = path.read_text()
    _require(re.search(r"^Networks are equivalent(?: after structural hashing)?\.", log, re.M)
             and "non-driven nets" not in log, f"{path}: missing equivalence result")


def _route(candidate):
    """Rebuild the pin and wire inventories and reconcile the pre-filler area."""
    summary, parts = evidence.inventory(candidate)
    _require(summary["sha256"]["interface.json"] == digest(candidate / "interface.json")
             and summary["coupling_ff"] > 0, "stale interface or missing coupling")
    return dict(route_sha256=digest(candidate / "route/summary.json"),
                cell_area_um2=summary["cell_area_um2"], core_area_um2=summary["core_area_um2"],
                parts=parts)


def _archive(candidate, path, measurements):
    """Save proof and route inputs in the flat layout accepted by qualification._unpack."""
    names = set(_read(candidate / "proof.json")["sha256"]) - {mapper.TT}
    names.add("proof.json")
    if (candidate / "route/summary.json").is_file():
        names.update("route/" + name for name in ROUTE_INPUTS)
        names.update(name for name in ("schedule.json", "wave_place.json", "wave_route.json")
                     if (candidate / name).is_file())
    sources = {name: candidate / name for name in names}
    sources.update(measurements)
    _pack(sources, path)


def _pack(sources, path):
    with tarfile.open(path, "x:xz") as archive:
        for name, source in sorted(sources.items()):
            member = tarfile.TarInfo(name)
            member.size = source.stat().st_size
            member.mode = 0o644
            with source.open("rb") as stream:
                archive.addfile(member, stream)


def _deck(candidate, folder, meta):
    """Rebuild the exact circuit and stimulus using the staged model pin lists."""
    hashes = meta["sha256"]
    _require(hashes.keys() == MODELS | {"run.sp"} and all(
        digest(folder / name) == value for name, value in hashes.items()), f"{folder}: changed deck or model")
    ports = {}
    for name in ("hd.spice", "pulse_relay.spice"):
        for kind, pins in re.findall(r"^\.subckt (\S+) (.+)$", (folder / name).read_text(), re.M):
            _require(kind not in ports, f"duplicate .subckt {kind}")
            ports[kind] = pins.split()
    design, _, nodes, wires, stats = spice.load_route(candidate)
    words = meta["words"]
    text, generated = spice.deck(design, meta["schedule"], words, ports, nodes, wires,
                                 generic_vectors.expected(design, words), "tt", 5, threads=meta["threads"])
    _require(text == (folder / "run.sp").read_text() and stats == meta["interconnect"]
             and all(meta[key] == value for key, value in generated.items()),
             f"{folder}: deck differs from the routed design or schedule")


def _measure(candidate, folder, read_ps):
    """Remeasure every sample before reducing the trace to a report and energy intervals."""
    meta = _read(folder / "meta.json")
    result = _read(folder / "results.json")
    _deck(candidate, folder, meta)
    measured = generic_transient.measure(meta, folder / "trace.raw", read_ps)
    log = (folder / "run.log").read_text()
    version = re.search(r"(ngspice-\S+) done", log)
    _require(version and not re.search(r"warning|error|aborted", log, re.I), f"{folder}: ngspice failed")
    measured.update(input_words=meta["words"], ngspice=version[1],
                    meta_sha256=digest(folder / "meta.json"), **{key: meta[key] for key in BURST_FIELDS})
    _require(measured == result, f"{folder}: results differ from the raw trace")
    return result


def _failed_guard(folder, role):
    """Keep the sampled rail endpoints for a single D failure, including the failing pin."""
    from surfing.tile.trace import edges, read_raw
    from . import check

    result = _read(folder / "results.json")
    if result["errors"] != {"d": 1}:
        return None
    meta = _read(folder / "meta.json")
    diagnostic = result["diagnostics"][0]
    pin, word = diagnostic["pin"], diagnostic["word"]
    pulse = next(p for bank in meta["stages"] for p in bank["pulses"] if p["d"] == pin)
    time, volts = read_raw(folder / "trace.raw", meta["stop_ps"])
    e = edges(time, volts[pulse["e"]], .1 * meta["supply_v"])
    opening, closing = e["rise_ps"][word], e["fall_ps"][word]
    band = check.settled(time, volts[pin], pulse["values"][word], opening, closing, meta["supply_v"])
    if band is None:
        return None
    start, end = (round(t, 3) for t in band)
    return dict(role=role, pin=pin, word=word, samples_sha256=result["samples_sha256"],
                e_ps=[opening, closing], d_ps=[start, end],
                setup_ps=round(opening - start, 3), hold_ps=round(end - closing, 3))


def _verify_guard(candidate, prefix, witness):
    """Check the recorded endpoints against the original diagnostic and guard."""
    role = witness["role"]
    result = _read(candidate / f"{prefix}_{role}_results.json")
    diagnostic = result["diagnostics"][0]
    opening, closing = witness["e_ps"]
    start, end = witness["d_ps"]
    guard = result["guard_ps"]
    _require(result["errors"] == {"d": 1} and result["samples_sha256"] == witness["samples_sha256"]
             and all(witness[key] == diagnostic[key] for key in ("pin", "word"))
             and witness["setup_ps"] == round(opening - start, 3) and witness["hold_ps"] == round(end - closing, 3)
             and start <= opening < closing <= end and min(witness["setup_ps"], witness["hold_ps"]) < guard
             and f"from {opening - guard:.3f} to {closing + guard:.3f} ps" in diagnostic["reason"],
             f"{role}: inconsistent guard failure")


def _energy(result):
    """Recompute the occupied interval, excluding fill and drain."""
    count, period, read = result["launches"], result["period_ps"], result["read_ps"]
    intervals = result["intervals_pj"]
    total = result["energy_pj"]
    _require(len(intervals) == count and isfinite(total) and total > 0
             and isclose(total, result["before_first_edge_pj"] + sum(intervals) + result["drain_pj"],
                         rel_tol=0, abs_tol=(count + 3) * .5e-6)
             and result["energy_fj_per_word"] == round(1000 * total / count, 6),
             "inconsistent burst energy")
    first = ceil(read / period) if read is not None else None
    _require(result["occupied_start"] == result["words_in_flight"] == first, "incorrect fill length")
    mean = power = None
    if first is not None and first < count:
        occupied = sum(intervals[first:count]) / (count - first)
        _require(0 < occupied <= total, "invalid occupied energy")
        mean, power = round(occupied, 6), round(1000 * occupied / period, 6)
    _require(result["occupied_pj"] == mean and result["occupied_mw"] == power,
             "inconsistent occupied energy or power")


def _burst(candidate, top, folder, schedule, rows, read_ps, *, publishing):
    """Recheck the operands, settled relay bits and fixed-read verdict for one burst."""
    meta_path = folder / "meta.json" if publishing else folder.with_name(folder.name + "_meta.json")
    meta = _read(meta_path)
    result = (_measure(candidate, folder, read_ps) if publishing else
              _read(folder.with_name(folder.name + "_results.json")))
    design = _read(candidate / "design.json")
    summary = _read(candidate / "route/summary.json")
    words, expected = map(list, zip(*rows, strict=True))
    _require(expected == [generic_bench._expected(top, word) for word in words]
             and expected == generic_vectors.results(design, words), f"{folder}: independent reference mismatch")
    _require(meta["schedule"] == schedule and meta["words"] == result["input_words"] == words
             and meta["expected_words"] == result["expected_words"] == expected
             and result["launches"] == len(words) and result["samples"] > len(words)
             and result["meta_sha256"] == digest(meta_path)
             and meta["input_ports"] == design["inputs"] and meta["output_ports"] == design["outputs"]
             and meta["interface_sha256"] == digest(candidate / "interface.json")
             and meta["route_summary_sha256"] == digest(candidate / "route/summary.json")
             and meta["route_sha256"] == summary["sha256"]
             and meta["area_um2"] == result["area_um2"] == summary["cell_area_um2"]
             and meta["hd_revision"] == hd.REV and meta["threads"] == 1
             and all(meta[key] == result[key] for key in BURST_FIELDS)
             and all(meta[key] == value for key, value in CONDITIONS.items()),
             f"{folder}: changed simulation input or provenance")
    _require(result["sha256"].keys() == MODELS | {"run.sp"}
             and all(re.fullmatch(r"[0-9a-f]{64}", value) for value in
                     (*result["sha256"].values(), result["samples_sha256"]))
             and re.fullmatch(r"ngspice-[\d.]+", result["ngspice"]),
             f"{folder}: missing trace, deck or model hashes")
    fit_banks._validate_schedule(meta)
    generic_transient.inventory(meta)
    bits = generic_vectors.expected(design, words)
    relays = {cell["name"]: cell for cell in design["cells"] if cell["type"] == mapper.RELAY}
    counts = [bank["relays"] for bank in design["banks"]]
    _require(meta["relay_counts"] == counts == [stage["pulses"] for stage in result["stages"]]
             and [stage["stage"] for stage in result["stages"]] == list(range(len(counts))),
             f"{folder}: incomplete relay coverage")
    for i, bank in enumerate(meta["stages"]):
        for relay in bank["pulses"]:
            name = relay["name"]
            cell = relays.pop(name)
            _require(cell["stage"] == i and relay["values"] == [word[name] for word in bits]
                     and relay.get("output") == (cell["pins"]["X"] if i == len(counts) - 1 else None),
                     f"{folder}: wrong relay bits at {name}")
    _require(not relays and result["period_ps"] == schedule["period_ps"]
             and result["guard_ps"] == schedule["guard_ps"] == 30 and result["read_guard_ps"] == 20
             and result["fixed_read"] is (read_ps is not None)
             and (read_ps is None or result["read_ps"] == read_ps), f"{folder}: changed read or schedule")
    passed = not result["errors"]
    _require(result["passed"] is passed and result["verdict"] == ("pass" if passed else "fail")
             and bool(result["diagnostics"]) == (not passed), f"{folder}: inconsistent verdict")
    if passed:
        margin = result["margin_ps"]
        _require(result["observed_words"] == expected and result["read_ps"] > 0
                 and len(margin) == 2 and min(margin) == result["min_margin_ps"] >= 20
                 and (read_ps is not None or abs(margin[0] - margin[1]) <= .002)
                 and all(stage["min_d_margin_ps"] >= 30 for stage in result["stages"]),
                 f"{folder}: failed output, read margin or data guard")
    _energy(result)
    return result


def _trial(candidate, top, out, trial, vectors, *, fixed, measurements=None, probe=None):
    """Retain every measured attempt, including rejected seeds and intermediate fits."""
    publishing = measurements is not None
    route_hashes = _read(candidate / "route/summary.json")["sha256"]
    generic_bench._ports(top, _read(candidate / "interface.json"))
    attempts = trial["attempts"]
    selected = trial.get("folder")
    if fixed:
        _require(selected == "." and not attempts, "expected a frozen replay without calibration")
        attempts = [dict(folder=".", bursts=trial["bursts"], schedule_sha256=trial["schedule_sha256"])]
    else:
        _require("holdout" not in trial["calibration_roles"], "holdout used to fit a schedule")
    if selected is not None:
        _require(trial["route_sha256"] == route_hashes and trial["period_ps"] == trial["schedule"]["period_ps"]
                 and trial["launches"] == sum(b["launches"] for b in trial["bursts"].values())
                 and trial["passed"] is (trial["bursts"].keys() == vectors.keys()
                                         and all(b["passed"] for b in trial["bursts"].values())),
                 "incomplete or inconsistent qualification")
    else:
        _require(not trial["passed"] and not trial["bursts"] and trial["error"], "missing rejection")
    captures = {}
    for attempt in attempts:
        name = attempt["folder"]
        _require(name == "." or name.isidentifier(), f"invalid attempt {name}")
        prefix = "comparison" if fixed else name
        source = out / name
        plan = source / "schedule.json" if publishing else out / f"{prefix}_schedule.json"
        schedule = _read(plan)
        _require(digest(plan) == attempt["schedule_sha256"], f"{name}: changed timing plan")
        if probe is None:
            generic_tune._validate(schedule, route_hashes)
        else:
            from . import generic_probe_tune

            generic_probe_tune._validate(schedule, probe)
        if publishing:
            measurements[f"{prefix}_schedule.json"] = plan
        if name == selected:
            _require(schedule == trial["schedule"] and digest(plan) == trial["schedule_sha256"],
                     "frozen schedule differs from the measured plan")
        calibration = schedule.get("calibration")
        if calibration and not fixed:
            previous = captures[calibration["source"]]
            for role, trace in calibration["traces"].items():
                _require(previous[role]["samples_sha256"] == trace["samples_sha256"],
                         f"{name}: calibration used a foreign trace")
        roles = dict(attempt["bursts"])
        if name == selected:
            roles.update(trial["bursts"])
        _require(roles.keys() <= vectors.keys() and (fixed or "training" in roles)
                 and ("holdout" not in roles or name == selected), f"{name}: unexpected burst")
        read = trial["read_ps"] if fixed else None
        captures[name] = {}
        for role in vectors:
            if role not in roles:
                continue
            if publishing:
                folder = source / role
                for file in ("meta.json", "results.json"):
                    measurements[f"{prefix}_{role}_{file}"] = folder / file
            else:
                folder = out / f"{prefix}_{role}"
            result = _burst(candidate, top, folder, schedule, vectors[role], read, publishing=publishing)
            _require(all(result[k] == v for k, v in roles[role].items()), f"{name}/{role}: stale burst")
            if role == "training" and not fixed:
                read = result["read_ps"]
            captures[name][role] = result
    bursts = [b for attempt in captures.values() for b in attempt.values()]
    _require(len({b["samples_sha256"] for b in bursts}) == len(bursts), "reused raw trace")
    if selected is not None:
        _require(captures[selected] == trial["bursts"]
                 and all(b["read_ps"] == trial["read_ps"] for b in captures[selected].values())
                 and trial["fresh_occupied_pj"] == trial["bursts"].get("fresh", {}).get("occupied_pj"),
                 "frozen trial changed since simulation")
    return captures


def _comparison(candidate, trial, comparison, vectors, baseline):
    """Calculate the P30 result using the frozen generic timing and matched VDD intervals."""
    for key in ("period_ps", "read_ps", "schedule", "route_sha256"):
        _require(comparison[key] == trial[key], f"postcheck changed {key}")
    period = baseline["schedule"]["period_ps"]
    area = baseline["route"]["cell_area_um2"]
    actual = _read(candidate / "route/summary.json")["cell_area_um2"]
    p30_words = {word for rows in vectors.values() for word, _ in rows}
    generic_words = generic_vectors.bursts(_read(candidate / "design.json"))
    overlap = {role: [f"{word:08x}" for word, _ in words if word in p30_words]
               for role, words in generic_words.items()}
    _require(not overlap["holdout"], "P30 overlaps the generic holdout")
    tested = comparison["bursts"]
    roles = ["fresh", *(role for role in vectors if role != "fresh")]
    roles = roles[:len(tested)]
    _require(set(tested) == set(roles) and tested, "unexpected P30 replay sequence")
    passed = comparison["passed"]
    return dict(passed=passed, launches=comparison["launches"], roles=roles,
                target_ps=period * 105 // 100, within_target=passed and 100 * trial["period_ps"] <= 105 * period,
                p30_period_ps=period, p30_area_um2=area,
                period_change_pct=round(100 * (trial["period_ps"] / period - 1), 3),
                area_change_pct=round(100 * (actual / area - 1), 3), shared_words=overlap,
                energy=generic_bench.compare_energy(baseline, tested["fresh"]), error=comparison.get("error"))


def _dynamic(candidate, top, out, *, measurements=None, repair=False):
    """Verify generic qualification and, for a frozen dot, the seven P30 bursts."""
    publishing = measurements is not None
    path = out / "summary.json" if publishing else out / "qualification.json"
    trial = _read(path)
    vectors = generic_vectors.bursts(_read(candidate / "design.json"))
    _require(len({w for rows in vectors.values() for w, _ in rows}) == 24, "reused generic qualification vectors")
    captures = _trial(candidate, top, out, trial, vectors, fixed=False, measurements=measurements)
    row = {k: trial.get(k) for k in ("passed", "period_ps", "read_ps", "launches", "fresh_occupied_pj", "error")}
    row.update(attempts=trial["attempts"], selected=trial.get("folder"))
    if publishing:
        measurements["qualification.json"] = path
    comparison = None
    if top == "dot4" and trial.get("folder") and (not repair or trial["passed"]):
        directory = out.parent / "comparison" if publishing else out
        path = directory / "summary.json" if publishing else out / "comparison.json"
        postcheck = _read(path)
        baseline, p30 = generic_bench.p30()
        _trial(candidate, top, directory, postcheck, p30, fixed=True, measurements=measurements)
        comparison = _comparison(candidate, trial, postcheck, p30, baseline)
        if publishing:
            measurements["comparison.json"] = path
    if trial.get("folder"):
        selected = captures[trial["folder"]]
        _require(set(selected) == {"training", "fresh", "holdout"}
                 and not trial.get("holdout_overlap_words"), "incomplete or repeated holdout")
        if trial["passed"]:
            row["min_d_ps"] = min(stage["min_d_margin_ps"] for burst in selected.values()
                                  for stage in burst["stages"])
        row["min_read_ps"] = min((b["min_margin_ps"] for b in selected.values()
                                  if b["min_margin_ps"] is not None), default=None)
    return row, comparison


def _vcs(logs, top, candidate):
    """Bind a CAE pass to the original RTL, mapped cells and generated vector stream."""
    mode = _read(logs / "plan.json")[top]
    version = "Y-2026.03_Full64"
    marker = f"PASS generic_tb top={top} mode={mode} launches={vcs_prepare.LAUNCHES}"
    simulation = logs / f"simulation_{top}.log"
    summary = (logs / "summary.log").read_text().splitlines()
    _require(f"Compiler version = VCS {version}" in (logs / "version.log").read_text()
             and summary[-2:] == ["Regression exit code 0", "Log transfer exit code 0, validation exit code 0"]
             and summary.count(marker) == simulation.read_text().splitlines().count(marker) == 1,
             f"{logs}: missing pinned VCS pass")
    inputs = {}
    for line in (logs / "inputs.sha256").read_text().splitlines():
        checksum, name = line.split()
        path = Path(name).relative_to("build/vcs", logs.name)
        _require(".." not in path.parts and digest(logs / path) == checksum, f"changed CAE input {name}")
        if path.parts[0] == top:
            inputs[path.name] = checksum
    hashes = {name: digest(logs / name) for name in ("inputs.sha256", "version.log", "summary.log",
                                                     f"compile_{top}.log", simulation.name)}
    result = dict(run=logs.name, version=version, marker=marker, seed=vcs_prepare.SEED, mode=mode,
                  launches=vcs_prepare.LAUNCHES, sha256=hashes, inputs=inputs)
    _check_vcs(result, top, candidate)
    return result


def _check_vcs(result, top, candidate):
    mode = result["mode"]
    marker = f"PASS generic_tb top={top} mode={mode} launches={vcs_prepare.LAUNCHES}"
    _require(mode in ("rtl", "mapped") and result["marker"] == marker and result["version"] == "Y-2026.03_Full64"
             and result["launches"] == vcs_prepare.LAUNCHES and result["seed"] == vcs_prepare.SEED,
             f"{top}: invalid VCS pass")
    ports = generic_bench.reference.MANIFEST[top]
    vectors = "".join(vcs_prepare.vectors(top, **ports))
    bench = vcs_prepare.bench(top, **ports, mapped=mode == "mapped")
    expected = {"rtl.sv": digest(KERNELS / f"{top}.sv"), "vectors.hex": sha256(vectors.encode()).hexdigest(),
                "generic_tb.sv": sha256(bench.encode()).hexdigest()}
    if mode == "mapped":
        for name in ("design.json", "interface.json", "mapped.v", "collapsed.v", "small.lib", "proof.json"):
            expected[name] = digest(candidate / name)
        _require("gates.v" in result["inputs"], "missing VCS gate models")
    _require(all(result["inputs"][name] == value for name, value in expected.items()),
             f"{top}: VCS used different inputs")


def _exhaustive(candidate, report):
    """Bind the extra 32-bit miter check to the two BLIFs in the archived proof."""
    _require(report["method"] == "exhaustive AIG miter" and report["inputs"] == 32
             and report["outputs"] == 10 and report["assignments"] == 1 << 32,
             "incomplete dot miter check")
    for name in ("ref.blif", "mapped.blif"):
        _require(report["sha256"][name] == digest(candidate / name), "miter used a different BLIF")


def _identity(candidate, top, routed):
    info = _proof(candidate, top)
    if routed:
        info.update(_route(candidate))
        info["schedule_sha256"] = digest(candidate / "schedule.json")
        info["openroad"] = (candidate / "route/route.log").read_text().splitlines()[0].strip()
    return info


def _normal(row):
    return {key: Path(value).name if key in ("candidate", "source", "out", "results") and value else value
            for key, value in row.items()}


def _verify_candidate(candidate, top, row, weights, routed):
    info = _identity(candidate, top, routed)
    if routed:
        plan = _read(candidate / "schedule.json")
        cost = dict(period_ps=row["estimated_period_ps"], energy_pj=row["estimated_energy_pj"],
                    area_um2=row["area_um2"])
        _require(row["sta_period_ps"] == plan["min_period_ps"]
                 and isclose(info["cell_area_um2"], row["area_um2"], rel_tol=1e-6)
                 and row["core_area_um2"] == info["core_area_um2"], f"{top}: stale routed measurements")
    else:
        cost = row
        _require(row["mapped_sha256"] == info["mapped_sha256"] and row["lowering"] == info["lowering"]
                 and row["banks"] == len(info["relays"]), f"{top}: stale shortlist entry")
    _require(row["score"] == generic.score(cost, weights), f"{top}: invalid ranking score")
    return info


def _publish_top(build, folder, top, bench, logs, exhaustive):
    """Cross-check the search, benchmark and trial summaries before archiving a kernel."""
    source = build / top
    search = _read(source / "search.json")
    record = bench["kernels"][top]
    physical = search["physical"]
    options, budget = bench["options"], bench["budget"]
    _require(search["top"] == top and search["options"] == options
             and record["search_sha256"] == digest(source / "search.json")
             and record["rtl_sha256"] == digest(KERNELS / f"{top}.sv")
             and physical["route_budget"] == budget["routes"] == record["routes"]
             and physical["weights"] == options["weights"]
             and record["static"] == generic_bench._static(source, top, search)
             and record["routed"] == generic_bench._routed(search)
             and record["rejected"] == physical["rejected"]
             and record["status"] in ("pass", "fail"), f"{top}: incomplete or mixed benchmark")
    saved = dict(top=top, status=record["status"], options=options, budget=budget,
                 rtl_sha256=record["rtl_sha256"], search_sha256=record["search_sha256"],
                 sources_sha256=bench["sources_sha256"],
                 liberty_sha256=search["liberty_sha256"], explored=len(search["explored"]),
                 static_rejections=search["rejected"], routes_used=physical["routes_used"],
                 rejected=[_normal(row) for row in physical["rejected"]],
                 static=[_normal(row) for row in record["static"]],
                 routed=[_normal(row) for row in record["routed"]],
                 dynamic=[], archives={}, vcs={})
    log = (Path(record["static"][0]["candidate"]) / "proof.log").read_text()
    saved["yosys"] = re.search(r"^ Yosys .*", log, re.M)[0].strip()
    if "winner" in record:
        saved["winner"] = _normal(record["winner"])
    if "comparison" in record:
        saved["comparison"] = _normal(record["comparison"])
        saved["baseline_sha256"] = digest(generic_bench.P30)
    trials = {row["candidate"]: row for row in search["qualification"]}
    for entry in record["static"] + record["routed"]:
        name = entry["candidate"]
        candidate = Path(name)
        routed = "rank" in entry
        info = _verify_candidate(candidate, top, entry, options["weights"], routed)
        files = {}
        if name in trials:
            trial = trials[name]
            out = Path(trial["out"])
            summary = _read(out / "summary.json")
            _require(all(trial[k] == v for k, v in summary.items()), f"{top}: qualification summary changed")
            row, comparison = _dynamic(candidate, top, out, measurements=files)
            saved["dynamic"].append(dict(row, candidate=candidate.name))
            if comparison is not None:
                _require(dict(comparison, results="summary.json") == saved["comparison"],
                         f"{top}: stale P30 comparison")
                if not comparison["passed"]:
                    role = comparison["roles"][-1]
                    saved["failed_guard"] = _failed_guard(out.parent / "comparison" / role, role)
            elif row["selected"] and not row["passed"]:
                saved["failed_guard"] = _failed_guard(out / row["selected"] / "holdout", "holdout")
        if exhaustive and top == "dot4" and route.ROOT / _read(exhaustive)["candidate"] == candidate:
            result = _read(exhaustive)
            _exhaustive(candidate, result)
            for file, value in result["sha256"].items():
                _require(digest(exhaustive.parent / file) == value, f"changed dot miter input {file}")
                if file not in ("ref.blif", "mapped.blif"):
                    files[file] = exhaustive.parent / file
            files["exhaustive.json"] = exhaustive
            info["exhaustive"] = result
        for log in logs:
            plan = _read(log / "plan.json")
            if top in plan and (plan[top] == "rtl" and not routed and not saved["vcs"]
                                or plan[top] == "mapped" and (log / top / "mapped.v").is_file()
                                and digest(log / top / "mapped.v") == info["mapped_sha256"]):
                if plan[top] == "mapped" and digest(log / top / "proof.json") != info["proof_sha256"]:
                    continue
                result = _vcs(log, top, candidate)
                saved["vcs"][result["mode"]] = dict(result, candidate=candidate.name)
        archive = folder / f"{top}-{candidate.name}.tar.xz"
        _archive(candidate, archive, files)
        saved["archives"][candidate.name] = dict(info, archive=archive.name, sha256=digest(archive))
    _require(len(saved["dynamic"]) == len(trials) == len(record["dynamic"]), f"{top}: missing calibration")
    for row, expected in zip(saved["dynamic"], record["dynamic"], strict=True):
        _require(all(row[k] == v for k, v in _normal(expected).items()), f"{top}: stale dynamic result")
    if exhaustive and top == "dot4":
        _require(any("exhaustive" in item for item in saved["archives"].values()), "unmatched dot miter")
    saved["manifest_sha256"] = _hash(saved)
    (folder / f"{top}.json").write_text(json.dumps(saved, indent=2, allow_nan=False) + "\n")
    return saved


def publish_repair(build, folder, tops, logs=(), exhaustive=None):
    """Keep repair trials separate from the original, fixed-budget benchmark."""
    bench = _read(build / "bench.json")
    dest = folder / "repair"
    dest.mkdir(exist_ok=True)
    for top in tops:
        record = read(folder / f"{top}.json")
        plan = bench["kernels"][top]
        path = build / top / "repair.json"
        repair = _read(path)
        _require(digest(path) == plan["repair_sha256"] and repair["selected"] == plan["selected"]
                 and repair["target_ps"] == bench["target_ps"] and repair["candidate"] == plan["candidate"],
                 f"{top}: repair plan changed")
        saved = {key: repair[key] for key in ("baseline_ps", "target_ps", "proposals", "rejected",
                                               "calibration", "selected")}
        saved.update(candidate=Path(repair["candidate"]).name, status=plan["status"],
                     parent_sha256=record["manifest_sha256"], sources_sha256=bench["sources_sha256"],
                     repair_sha256=digest(path))
        if repair["selected"]:
            child = repair.get("child")
            candidate = Path(child) if child else path.parent / "proposal"
            files = {}
            saved["proof"] = _identity(candidate, top, bool(child))
            if child:
                saved["routed"] = _normal(generic_bench._routed(repair)[0])
                trial = repair["qualification"]
                out = Path(trial["out"])
                summary = _read(out / "summary.json")
                _require(all(trial[k] == v for k, v in summary.items()), f"{top}: stale repair trial")
                row, comparison = _dynamic(candidate, top, out, measurements=files, repair=True)
                saved["dynamic"] = row
                if comparison is not None:
                    saved["comparison"] = comparison
                    _require(dict(comparison, results="summary.json") == _normal(plan["comparison"]),
                             "changed repair comparison")
            if repair["physical"] is not None:
                saved["route_rejections"] = [_normal(row) for row in repair["physical"]["rejected"]]
            for log in logs:
                if _read(log / "plan.json").get(top) == "mapped":
                    saved["vcs"] = _vcs(log, top, candidate)
            if top == "dot4" and exhaustive:
                result = saved["exhaustive"] = _read(exhaustive)
                _exhaustive(candidate, result)
                for file, value in result["sha256"].items():
                    _require(digest(exhaustive.parent / file) == value, f"changed repair miter input {file}")
                    if file not in ("ref.blif", "mapped.blif"):
                        files[file] = exhaustive.parent / file
            archive = dest / f"{top}.tar.xz"
            _archive(candidate, archive, files)
            saved["archive_sha256"] = digest(archive)
        saved["manifest_sha256"] = _hash(saved)
        with (dest / f"{top}.json").open("x") as out:
            json.dump(saved, out, indent=2, allow_nan=False)
            out.write("\n")
        _check_repair(record, folder)


def _repair_inputs(record, saved, parent):
    """Reconstruct the per-relay repair intervals from the named calibration pair."""
    from . import generic_repair_windows

    top = record["top"]
    target = saved["target_ps"]
    calibration = saved["calibration"]
    source = calibration["source"]
    _require(re.fullmatch(r"fit[1-9]\d*", source) and calibration["traces"].keys() == {"training", "fresh"}
             and calibration["schedule_sha256"] == digest(parent / f"{source}_schedule.json")
             and calibration["route_sha256"] == _read(parent / "route/summary.json")["sha256"],
             f"{top}: wrong repair source")
    for role, trace in calibration["traces"].items():
        results = parent / f"{source}_{role}_results.json"
        burst = _read(results)
        _require(trace["results_sha256"] == digest(results)
                 and all(trace[k] == burst[k] for k in ("meta_sha256", "samples_sha256", "input_words", "errors")),
                 f"{top}: stale {role} trace in repair")
    fitted = calibration["fitted"]
    expected = generic_repair_windows.intervals(_read(parent / "design.json"), fitted,
                                                period_ps=target, reserve_ps=calibration["reserve_ps"])
    for name, limits in expected.pop("relays").items():
        _require(all(calibration["relays"][name][k] == v for k, v in limits.items()),
                 f"{top}: changed relay limit for {name}")
    _require(all(calibration[k] == v for k, v in expected.items())
             and fitted["min_period_ps"] == saved["baseline_ps"], f"{top}: stale repair estimate")
    selected = saved["selected"]
    proposals = saved["proposals"]
    _require(all(p["meets_target"] == (p["projected_ps"] <= target) for p in proposals),
             f"{top}: invalid projected period")
    if selected:
        best = min(proposals, key=lambda p: (p["projected_ps"], p["area_um2"], p["energy_pj"], p["mapped_sha256"]))
        _require(best == selected and best["projected_ps"] < saved["baseline_ps"],
                 f"{top}: repair selection disagrees with projected ranking")


def _check_repair(record, folder):
    top = record["top"]
    path = folder / "repair" / f"{top}.json"
    saved = _read(path)
    _require(saved["manifest_sha256"] == _hash({k: v for k, v in saved.items() if k != "manifest_sha256"}),
             f"{top}: changed repair report")
    source = record["routed"][0]["candidate"]
    _require(source == saved["candidate"] and record["manifest_sha256"] == saved["parent_sha256"],
             f"{top}: repair belongs to another experiment")
    with qualification._unpack(folder / record["archives"][source]["archive"]) as parent:
        _repair_inputs(record, saved, parent)
    if not saved["selected"]:
        _require(saved["status"] == "no_proposal", f"{top}: no selected repair")
        return saved
    archive = path.with_suffix(".tar.xz")
    _require(digest(archive) == saved["archive_sha256"], f"{top}: changed repair archive")
    with qualification._unpack(archive) as candidate:
        info = _identity(candidate, top, "routed" in saved)
        _require(info == saved["proof"] and all(info[k] == saved["selected"][k] for k in
                                                 ("proof_sha256", "mapped_sha256")),
                 f"{top}: stale repair proof")
        if "vcs" in saved:
            _check_vcs(saved["vcs"], top, candidate)
        if "exhaustive" in saved:
            result = saved["exhaustive"]
            _exhaustive(candidate, result)
            _require(all(digest(candidate / name) == value for name, value in result["sha256"].items()),
                     "changed repair miter")
        if "dynamic" in saved:
            row, comparison = _dynamic(candidate, top, candidate, repair=True)
            _require(row == saved["dynamic"] and comparison == saved.get("comparison"),
                     f"{top}: repair qualification differs")
            _require(_read(candidate / "qualification.json")["target_ps"] == saved["target_ps"]
                     and (not row["passed"] or row["period_ps"] == saved["target_ps"]),
                     f"{top}: changed repair target")
            passed = row["passed"] and (top != "dot4" or comparison["within_target"])
            _require(saved["status"] == ("pass" if passed else "fail"), f"{top}: wrong repair verdict")
        else:
            _require(saved["status"] in ("planned", "fail"), f"{top}: repair has no qualification")
    return saved


def _validate(record, folder):
    top, budget = record["top"], record["budget"]
    _require(record["manifest_sha256"] == _hash({k: v for k, v in record.items() if k != "manifest_sha256"}),
             f"{top}: changed benchmark record")
    _require(record["rtl_sha256"] == digest(KERNELS / f"{top}.sv"), f"{top}: changed RTL")
    static, ranked, dynamic = record["static"], record["routed"], record["dynamic"]
    _require(0 < len(static) <= record["options"]["shortlist"] and budget["qualify"]
             and len(ranked) <= record["routes_used"] <= budget["routes"]
             and len(dynamic) <= budget["max_tunes"] and len(dynamic) <= len(ranked)
             and [row["candidate"] for row in dynamic] == [row["candidate"] for row in ranked[:len(dynamic)]],
             f"{top}: inconsistent search budget or qualification order")
    _require(all(rows == sorted(rows, key=lambda row: row["score"]) for rows in (static, ranked)),
             f"{top}: invalid ranking")
    keys = [row["candidate"] for row in static + ranked]
    _require(len(set(keys)) == len(keys) and record["archives"].keys() == set(keys), f"{top}: missing archive")
    for entry in static + ranked:
        name = entry["candidate"]
        info = record["archives"][name]
        archive = folder / f"{top}-{name}.tar.xz"
        _require(name.isidentifier() and archive.name == info["archive"] and digest(archive) == info["sha256"],
                 f"{top}: changed archive {name}")
        with qualification._unpack(archive) as candidate:
            identity = _verify_candidate(candidate, top, entry, record["options"]["weights"], "rank" in entry)
            _require(all(info[k] == v for k, v in identity.items())
                     and _read(candidate / "proof.json")["sha256"][mapper.TT] == record["liberty_sha256"],
                     f"{top}: proof or route differs from {name}")
            if "exhaustive" in info:
                result = _read(candidate / "exhaustive.json")
                _exhaustive(candidate, result)
                _require(result == info["exhaustive"] and all(
                    digest(candidate / file) == value for file, value in result["sha256"].items()),
                    f"{top}: changed miter")
            for mode, result in record["vcs"].items():
                if result["candidate"] == name:
                    _require(result["mode"] == mode, f"{top}: wrong VCS mode")
                    _check_vcs(result, top, candidate)
            if (candidate / "qualification.json").is_file():
                row, comparison = _dynamic(candidate, top, candidate)
                _require(dict(row, candidate=name) in dynamic, f"{top}: trial does not match {name}")
                if comparison is not None:
                    _require(dict(comparison, results="summary.json") == record["comparison"]
                             and digest(generic_bench.P30) == record["baseline_sha256"],
                             "changed P30 comparison")
                if record.get("failed_guard"):
                    _verify_guard(candidate, "comparison" if comparison else row["selected"], record["failed_guard"])
            else:
                _require(not any(row["candidate"] == name for row in dynamic), f"{top}: missing qualification")
    _require(all(v["candidate"] in keys for v in record["vcs"].values()), f"{top}: missing VCS candidate")
    _require(not any(row["selected"] for row in dynamic[:-1]), f"{top}: qualification continued after freeze")
    winner = record.get("winner")
    passed = bool(dynamic and dynamic[-1]["passed"])
    _require(bool(winner) == passed, f"{top}: qualification and winner disagree")
    if passed:
        selected = dynamic[-1]
        info = record["archives"][selected["candidate"]]
        _require(all(winner[k] == selected[k] for k in
                     ("candidate", "period_ps", "read_ps", "launches", "fresh_occupied_pj"))
                 and winner["area_um2"] == info["cell_area_um2"] and winner["core_area_um2"] == info["core_area_um2"]
                 and winner["banks"] == len(info["relays"]) and winner["rank"] == len(dynamic),
                 f"{top}: winner differs from the frozen trial")
    if top == "dot4":
        _require(("comparison" in record) == bool(dynamic and dynamic[-1]["selected"]), "missing P30 replay")
        passed = passed and record["comparison"]["within_target"]
    _require(record["status"] == ("pass" if passed else "fail"), f"{top}: invalid benchmark verdict")


def read(path):
    """Audit a saved benchmark without routing, loading device models or running a simulator."""
    record = _read(path)
    _require(record["top"] == path.stem and path.stem in generic_bench.TOPS, "invalid benchmark name")
    _validate(record, path.parent)
    return record


def _check_set(records):
    first = records[0]
    for record in records[1:]:
        _require(all(record[k] == first[k] for k in ("options", "budget", "liberty_sha256", "sources_sha256")),
                 "mixed search settings or source versions")


def _check_replay(records, folder):
    """Compare the recorded static search repetitions with each archived shortlist."""
    timing = _read(folder / "replay/retime.json")
    for record in records:
        for row in record["routed"]:
            key = f"{record['top']}/physical/{row['candidate']}"
            _require(timing[key] == dict(cost=True, schedule=True, score=True), f"{key}: changed extracted timing")
    for name in ("reproducibility.json", "compare.json", "current_replay.json", "official_current.json"):
        path = folder / "replay" / name
        report = _read(path)
        _require(not report["pending"], f"{name}: unfinished static comparison")
        for record in records:
            row = report["kernels"][record["top"]]
            _require(row["identical_search"] and row["identical_mappings"] and all(row["checks"].values())
                     and row["evaluated"] == record["explored"]
                     and row["mapped_sha256"] == [entry["mapped_sha256"] for entry in record["static"]],
                     f"{name}: static search differs for {record['top']}")


def publish(build, folder, *, logs=(), exhaustive=None, tops=generic_bench.TOPS):
    """Publish audited runs in a new directory. Keep all rejected measurements."""
    bench = _read(build / "bench.json")
    _require(set(tops) <= bench["kernels"].keys(), "missing benchmarks")
    if folder.exists():
        raise FileExistsError(f"choose a new destination instead of {folder}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent) as tmp:
        staging = Path(tmp) / "evidence"
        staging.mkdir()
        records = [_publish_top(build, staging, top, bench, logs, exhaustive) for top in tops]
        _check_set(records)
        for record in records:
            _validate(record, staging)
        staging.rename(folder)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="verify the saved reports offline")
    mode.add_argument("--publish", type=Path, metavar="BUILD", help="remeasure a completed benchmark")
    mode.add_argument("--publish-repair", type=Path, metavar="BUILD", help="audit a separate repair benchmark")
    mode.add_argument("--publish-probe", type=Path, metavar="BUILD", help="audit the timing-probe experiment")
    parser.add_argument("--folder", type=Path, default=FOLDER, help="evidence directory")
    parser.add_argument("--tops", nargs="+", choices=generic_bench.TOPS, default=generic_bench.TOPS)
    parser.add_argument("--vcs", nargs="+", type=Path, default=(), metavar="LOGS")
    parser.add_argument("--exhaustive", type=Path, metavar="DOT_MITER_RESULT")
    args = parser.parse_args()
    if args.publish:
        records = publish(args.publish.resolve(), args.folder, logs=args.vcs, exhaustive=args.exhaustive,
                          tops=args.tops)
    elif args.publish_repair:
        publish_repair(args.publish_repair.resolve(), args.folder, args.tops, args.vcs, args.exhaustive)
        return
    elif args.publish_probe:
        from . import generic_probe_evidence

        generic_probe_evidence.publish(args.publish_probe.resolve(), args.folder, args.tops)
        return
    elif args.vcs or args.exhaustive:
        parser.error("--vcs and --exhaustive require publication")
    else:
        records = [read(args.folder / f"{top}.json") for top in args.tops]
        _check_set(records)
        if (args.folder / "replay").is_dir():
            _check_replay(records, args.folder)
    for record in records:
        top = record["top"]
        trial = record["dynamic"][-1] if record["dynamic"] else {}
        if trial.get("selected"):
            print(top, "qualified" if trial["passed"] else "rejected", trial["period_ps"], "ps",
                  trial["launches"], "launches", "VCS", list(record["vcs"]))
        else:
            print(top, "no frozen schedule", "VCS", list(record["vcs"]))
        if "comparison" in record:
            comparison = record["comparison"]
            print("  P30", comparison["launches"], "launches",
                  "target met" if comparison["within_target"] else "target missed")
        if (args.folder / "repair" / f"{record['top']}.json").exists():
            repair = _check_repair(record, args.folder)
            print("  repair", repair["status"], "target", repair["target_ps"], "ps")
        if (args.folder / "probe" / f"{top}.json").exists():
            from . import generic_probe_evidence

            probe = generic_probe_evidence.check(args.folder, top)
            print("  probe", "qualified" if probe["passed"] else "rejected",
                  f"{probe['period_ps']} ps" if probe["period_ps"] else "no frozen schedule",
                  probe["launches"], "launches", "target met" if probe["meets_target"] else "target missed")
            if "comparison" in probe:
                comparison = probe["comparison"]
                print("    P30", comparison["launches"], "launches", "passed" if comparison["passed"] else "failed")


if __name__ == "__main__":
    main()
