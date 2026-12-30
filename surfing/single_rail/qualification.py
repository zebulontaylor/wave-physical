"""Archive or replay single-rail dot trials on their original coupled routes.

Run from wave-physical. --check audits the archives and saved measurements
offline. --replay NAME OUT repeats the recorded bursts with ngspice, or
remeasures an existing run with --measure-only. --publish VARIANT TRIAL
reads the native samples and rebuilds every deck before writing evidence.
"""

import argparse
from bisect import bisect_left
from contextlib import contextmanager
from hashlib import sha256
import json
from math import ceil, isclose, isfinite
from pathlib import Path
import re
import tarfile
from tempfile import TemporaryDirectory

from surfing.compile_dot.fast_dot import stimuli
from surfing.reference import hd
from surfing.reference.measure import energy
from surfing.tile.trace import edges, payload_sha256, read_raw
from surfing.wires.report import digest

from . import check, evidence, map as mapper, pulse_check, spice, stress


FOLDER = Path(__file__).with_name("evidence") / "near_ns"
ROLES = dict(training="carry", fresh="fresh", challenge="train", holdout="holdout")
MODELS = {"and.spice", "hd.spice", "models.spice", "pulse_relay.spice"}
STEP_PS = 5
DATA_GUARD_PS = 30
READ_GUARD_PS = 20
APERTURE_PS = 20


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _json(path):
    return json.loads(path.read_text())


def _hash(record):
    return sha256(json.dumps(record, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _name(name):
    _require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name), "invalid trial name")
    return name


@contextmanager
def _unpack(archive):
    """Accept only the flat mapping and route files written by evidence.bundle."""
    with TemporaryDirectory() as temp, tarfile.open(archive, "r:xz") as tar:
        variant = Path(temp)
        for member in tar:
            path = Path(member.name)
            _require(member.isfile() and path.parent in (Path("."), Path("route"))
                     and path.name not in ("", ".."), f"invalid archive member {member.name}")
            dest = variant / path
            dest.parent.mkdir(exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(tar.extractfile(member).read())
        yield variant


def _route(variant):
    route, parts = evidence.inventory(variant)
    design = _json(variant / "design.json")
    banks = design["banks"]
    _require(design["inputs"] == mapper.INPUTS and design["outputs"] == mapper.OUTPUTS
             and design["sha256"][mapper.RTL.name] == digest(mapper.RTL)
             and route["coupling_ff"] > 0 and route["top"] == "dot4_sr",
             "expected the routed unsigned dot with coupled wires")
    counts = [0] * len(banks)
    for cell in design["cells"]:
        if cell["type"] == mapper.RELAY:
            counts[cell["stage"]] += 1
    _require(counts == [b["relays"] for b in banks] and counts[-1] == 10
             and all(counts) and sum(counts) == parts["pulse"]["cells"],
             "inconsistent relay banks")
    _require(re.search(r"^Networks are equivalent(?: after structural hashing)?\.",
                       (variant / "cec.log").read_text(), re.M), "missing arithmetic proof")
    fields = dict(route=route, parts=parts, banks=banks)
    if (variant / "balance.json").exists():
        fields["balance"] = _json(variant / "balance.json")
    return fields


def _schedule(record):
    schedule = record["schedule"]
    period, duration = schedule["period_ps"], schedule["eval_width_ps"]
    stages = schedule["stages"]
    _require(type(period) is int and type(duration) is int and 40 < duration < period - 40
             and schedule["guard_ps"] == DATA_GUARD_PS and len(stages) == len(record["banks"]),
             "invalid period, bank count or data guard")
    for phase, start, width, stage in zip(schedule["phases_ps"], schedule["eval_ps"],
                                          schedule["widths_ps"], stages, strict=True):
        _require(0 <= phase < start and 40 < width < period - 40
                 and start + duration < phase + width and stage["advance_ps"] == start - phase
                 and stage["min_eval_ps"] >= duration - 20 and stage["min_leaf_ps"] >= width - 20
                 and stage["x_late_ps"] > 0 and stage["reset_late_ps"] > 0,
                 "invalid FAST or E timing")
    calibration = schedule.get("calibration", {})
    _require(calibration.get("route_sha256", record["route"]["sha256"]) == record["route"]["sha256"]
             and "holdout" not in calibration.get("traces", {}), "invalid calibration source")


def _leaves(meta, time, volts):
    """Measure each local clock pair at half supply and each E peak at its pin."""
    supply = meta["supply_v"]
    rows = []
    for stage in meta["stages"]:
        # Keep the measured widths of short pulses. The qualification audit
        # independently applies the required widths before accepting a burst.
        bounds = dict(stage, min_leaf_ps=0, min_eval_ps=0)
        clocks = pulse_check.clocks(bounds, meta["launches_ps"], meta["period_ps"],
                                    time, volts, supply, lambda *fault: None)
        widths, peaks, fast_widths, leads, trails = [], [], [], [], []
        high_times, reserves = [], []
        for pulse in stage["pulses"]:
            e, fast = pulse["e"], pulse["fast"]
            if e not in clocks:
                # A weak E pulse can miss a threshold entirely. Measure its
                # peak before the following launch's pulse starts.
                for launch in meta["launches_ps"]:
                    start = launch + stage["eval_open_ps"]
                    left = bisect_left(time, start)
                    right = bisect_left(time, start + meta["period_ps"])
                    peaks.append(max(volts[e][left:right]))
            if e not in clocks or fast not in clocks:
                continue
            high = edges(time, volts[e], .9 * supply)
            for i, (enable, gate) in enumerate(zip(clocks[e], clocks[fast], strict=True)):
                left, right = bisect_left(time, enable[0]), bisect_left(time, enable[3])
                peaks.append(max(volts[e][left:right]))
                high_times.append(high["fall_ps"][i] - high["rise_ps"][i])
                widths.append(enable[2] - enable[1])
                fast_widths.append(gate[2] - gate[1])
                leads.append(enable[1] - gate[1])
                trails.append(gate[2] - enable[2])
                reset = meta["launches_ps"][i] + stage["close_ps"] + stage["reset_late_ps"] + meta["guard_ps"]
                next_fast = clocks[fast][i + 1][0] if i + 1 < len(clocks[fast]) else time[-1]
                reserves.append(next_fast - reset)
        rows.append(dict(min_e_leaf_ps=round(min(widths), 3) if widths else None,
                         min_e_peak_v=round(min(peaks), 6) if peaks else None,
                         min_e_above_90_ps=round(min(high_times), 3) if high_times else None,
                         min_reset_reserve_ps=round(min(reserves), 3) if reserves else None,
                         min_fast_leaf_ps=round(min(fast_widths), 3) if fast_widths else None,
                         min_fast_lead_ps=round(min(leads), 3) if leads else None,
                         min_fast_trail_ps=round(min(trails), 3) if trails else None))
    return rows


def _measure(variant, schedule, folder, words, read_ps, *, measure_only, directed=False, seed=None):
    """Bind the saved trace to a regenerated deck and the expected relay values."""
    with TemporaryDirectory() as tmp:
        dest = Path(tmp) / "deck" if measure_only else folder
        meta = spice.prepare(variant, schedule, dest, words, step_ps=STEP_PS)
    if measure_only:
        _require(meta == _json(folder / "meta.json")
                 and all(digest(folder / name) == value for name, value in meta["sha256"].items()),
                 f"simulation inputs changed in {folder}")
    else:
        spice.simulate(folder)
    raw = folder / "trace.raw"
    time, volts = read_raw(raw, meta["stop_ps"])
    result = (stress.audit if directed else pulse_check.audit)(meta, time, volts, read_ps)
    if directed:
        result["route_sha256"] = meta["route_sha256"]
        if seed is not None:
            result["seed"] = seed
    result.update(samples_sha256=payload_sha256(raw), sha256=meta["sha256"],
                  interconnect=meta["interconnect"], corner=meta["corner"],
                  step_ps=meta["step_ps"], supply_v=meta["supply_v"])
    if measure_only:
        _require(result == _json(folder / "results.json"), f"measurement changed in {folder}")
    else:
        (folder / "results.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    if not directed:
        result["d_limits"], result["d_failures"] = stress.data_windows(meta, time, volts)
        result["read_failures"] = stress.read_failures(meta, time, volts, result) if result["read_ps"] else []
    with raw.open("rb") as stream:
        version = re.search(rb"ngspice-[\d.]+", stream.read(512))
    _require(version, f"missing ngspice version in {folder}")
    launches = meta["launches_ps"]
    draw = energy(time, volts["i(vdd)"], meta["supply_v"], launches + [launches[-1] + meta["period_ps"]])
    result.update(input_words=[f"{word:08x}" for word in words], ngspice=version[0].decode(),
                  data_slew_ps=meta["data_slew_ps"], phase_slew_ps=meta["phase_slew_ps"],
                  temperature_c=meta["temperature_c"], output_load_ff=meta["output_load_ff"],
                  hd_revision=meta["hd_revision"], meta_sha256=digest(folder / "meta.json"),
                  intervals_pj=draw["root_intervals_pj"], before_first_edge_pj=draw["before_first_edge_pj"])
    return result, _leaves(meta, time, volts)


def _energy(burst):
    """Count complete launch periods after the first read, excluding the drain."""
    count, period, read = burst["launches"], burst["period_ps"], burst["read_ps"]
    intervals = burst["intervals_pj"]
    total = burst["energy_pj"]
    _require(len(intervals) == count + 1 and isfinite(total) and total > 0
             and isclose(total, burst["before_first_edge_pj"] + sum(intervals),
                         rel_tol=0, abs_tol=(count + 3) * .5e-6)
             and burst["energy_fj_per_word"] == round(1000 * total / count, 6),
             "inconsistent burst energy")
    start = ceil(read / period) if read is not None else None
    _require(burst["occupied_start"] == burst["words_in_flight"] == start,
             "wrong first occupied period")
    if start is None or start >= count:
        _require(burst["occupied_pj"] is None and burst["occupied_mw"] is None,
                 "energy claimed without an occupied period")
    else:
        occupied = sum(intervals[start:count]) / (count - start)
        _require(0 < occupied <= total and burst["occupied_pj"] == round(occupied, 6)
                 and burst["occupied_mw"] == round(1000 * occupied / period, 6),
                 "inconsistent occupied energy or power")


def _burst(record, role, burst, leaves, vectors):
    schedule, route, training = record["schedule"], record["route"], record["training"]
    words, expected = zip(*vectors)
    _require(burst["input_words"] == [f"{w:08x}" for w in words]
             and burst["expected_words"] == list(expected) and burst["launches"] == len(words)
             and burst["samples"] > len(words), f"changed operands or expected sums in {role}")
    _require(burst["corner"] == "tt" and burst["supply_v"] == 1.8 and burst["temperature_c"] == 25
             and burst["step_ps"] == STEP_PS and burst["data_slew_ps"] == 30
             and burst["phase_slew_ps"] == 40 and burst["output_load_ff"] == 6
             and burst["period_ps"] == schedule["period_ps"]
             and burst["guard_ps"] == DATA_GUARD_PS and burst["read_guard_ps"] == READ_GUARD_PS
             and burst["area_um2"] == route["cell_area_um2"], f"changed simulation conditions in {role}")
    rc = burst["interconnect"]
    _require(rc == training["interconnect"] and isclose(rc["coupling_ff"], route["coupling_ff"], abs_tol=1e-5)
             and all(rc[k] > 0 for k in ("resistors", "ground_caps", "coupling_caps")),
             f"changed interconnect in {role}")
    hashes = burst["sha256"]
    _require(hashes.keys() == MODELS | {"run.sp"} and burst["hd_revision"] == hd.REV
             and all(hashes[k] == training["sha256"][k] for k in MODELS)
             and all(re.fullmatch("[0-9a-f]{64}", value) for value in
                     (*hashes.values(), burst["samples_sha256"], burst["meta_sha256"]))
             and burst["ngspice"] == training["ngspice"]
             and re.fullmatch(r"ngspice-[\d.]+", burst["ngspice"]), f"changed models or hashes in {role}")
    _require(burst["fixed_read"] is (role != "training") and burst["read_ps"] == record["read_ps"],
             f"changed read delay in {role}")
    _energy(burst)
    stages = burst["stages"]
    _require(len(stages) == len(leaves) == len(record["banks"])
             and all(s["stage"] == i and s["pulses"] == b["relays"]
                     for i, (s, b) in enumerate(zip(stages, record["banks"], strict=True))),
             f"incomplete relay coverage in {role}")
    _require(len(burst["d_limits"]) == len(stages)
             and len(burst["d_failures"]) == burst["errors"].get("d", 0)
             and len({f["launch"] for f in burst["read_failures"]}) == burst["errors"].get("output", 0),
             f"incomplete guard failures in {role}")
    if burst["verdict"] == "fail":
        _require(burst["errors"] and burst["diagnostics"], f"missing rejection in {role}")
        return
    _require(burst["verdict"] == "pass" and not burst["errors"] and not burst["diagnostics"]
             and burst["observed_words"] == list(expected), f"wrong sums or failed checks in {role}")
    margins = burst["margin_ps"]
    _require(isfinite(burst["read_ps"]) and burst["read_ps"] > 0 and len(margins) == 2
             and min(margins) >= READ_GUARD_PS and burst["min_margin_ps"] == min(margins)
             and burst["occupied_pj"] is not None, f"invalid output read in {role}")
    if role == "training":
        _require(abs(margins[0] - margins[1]) <= .002, "training read is off center")
    for i, (stage, timing, leaf) in enumerate(zip(stages, schedule["stages"], leaves, strict=True)):
        limits = burst["d_limits"][i]
        _require(limits["stage"] == i and limits["measured"] == stage["pulses"] * len(words)
                 and stage["min_d_margin_ps"] == min(limits["setup"]["setup_ps"], limits["hold"]["hold_ps"])
                 and stage["min_d_margin_ps"] >= DATA_GUARD_PS
                 and all(stage[k] > 0 for k in ("max_x_delay_ps", "max_reset_delay_ps", "min_x_high_ps"))
                 and leaf["min_e_peak_v"] >= .9 * burst["supply_v"]
                 and leaf["min_e_above_90_ps"] >= 0 and leaf["min_reset_reserve_ps"] >= 0
                 and leaf["min_e_leaf_ps"] >= timing["min_eval_ps"]
                 and leaf["min_fast_leaf_ps"] >= timing["min_leaf_ps"]
                 and min(leaf["min_fast_lead_ps"], leaf["min_fast_trail_ps"]) >= APERTURE_PS,
                 f"invalid relay guard or pulse in {role} bank {i}")


def _summary(record):
    """Report the four nominal bursts and the independent stress outcome separately."""
    roles = [role for role in ROLES if role in record]
    _require(roles and roles == list(ROLES)[:len(roles)], "missing or reordered qualification burst")
    failures = [role for role in roles if record[role]["verdict"] == "fail"]
    extra = record["stress"]
    stress_verdict = "untested"
    if extra:
        stress_verdict = "pass" if all(b["verdict"] == "pass" for b in extra.values()) else "fail"
    if failures:
        _require(failures == [roles[-1]], "qualification continued after a failed burst")
        return dict(verdict="fail", failed_role=roles[-1], overall_verdict="fail", stress_verdict=stress_verdict)
    if len(roles) < len(ROLES):
        return dict(verdict="training", overall_verdict="training", stress_verdict=stress_verdict)
    period, route = record["schedule"]["period_ps"], record["route"]
    overall = "nominal_only" if stress_verdict == "untested" else stress_verdict
    return dict(verdict="pass", overall_verdict=overall, stress_verdict=stress_verdict, gdots_s=1000 / period,
                gdots_s_mm2=1e9 / (period * route["core_area_um2"]),
                gdots_s_mm2_cell=1e9 / (period * route["cell_area_um2"]),
                min_margin_ps=min(record[role]["min_margin_ps"] for role in roles),
                min_d_margin_ps=min(s["min_d_margin_ps"] for role in roles for s in record[role]["stages"]))


def validate(record, folder=FOLDER):
    """Reaudit the archived placement, mapping and wires, then verify the saved results."""
    try:
        archive = Path(record["archive"])
        _require(archive.parent in (Path("."), Path("..")) and archive.name.endswith(".tar.xz")
                 and digest(folder / archive) == record["archive_sha256"], "changed route archive")
        with _unpack(folder / archive) as variant:
            route = _route(variant)
        _require(all(record[k] == v for k, v in route.items()), "archive does not match the trial")
        _schedule(record)
        vectors = stimuli()
        roles = [role for role in ROLES if role in record]
        _require(record["leaf_measurements"].keys() == set(roles), "missing leaf measurements")
        for role in roles:
            _burst(record, role, record[role], record["leaf_measurements"][role], vectors[ROLES[role]])
        summary = _summary(record)
        keys = {"failed_role", "gdots_s", "gdots_s_mm2", "gdots_s_mm2_cell", "min_margin_ps", "min_d_margin_ps"}
        _require(all(record.get(k) == summary.get(k) for k in keys | summary.keys()),
                 "inconsistent verdict, rate or margins")
        _require((type(record.get("marker")) is int and record["marker"] >= 24)
                 if record["verdict"] == "pass" else "marker" not in record, "invalid chart marker")
        _require(not record["stress"] or record["verdict"] == "pass", "stress requires a qualified trial")
        for name, burst in record["stress"].items():
            _require(_name(name) not in ROLES, "stress label conflicts with qualification burst")
            words = [int(word, 16) for word in burst["input_words"]]
            _require(words == burst["words"] and burst["route_sha256"] == record["route"]["sha256"]
                     and (name != "directed" or tuple(words) == stress.DIRECTED),
                     f"changed stress inputs in {name}")
            if "seed" in burst or name == "random":
                _require(type(burst["seed"]) is int and words == stress.random_words(len(words), burst["seed"]),
                         f"random inputs differ from the recorded seed in {name}")
            _burst(record, name, burst, burst["leaf_measurements"], [(w, check.dot4(w)) for w in words])
        bursts = [record[role] for role in roles] + list(record["stress"].values())
        _require(len({b["samples_sha256"] for b in bursts}) == len({b["sha256"]["run.sp"] for b in bursts})
                 == len(bursts), "reused transient or deck")
        _require(record["manifest_sha256"] == _hash({k: v for k, v in record.items() if k != "manifest_sha256"}),
                 "changed measurement or provenance")
    except (KeyError, TypeError, IndexError) as error:
        raise ValueError("incomplete trial evidence") from error


def read(path):
    path = Path(path)
    record = _json(path)
    _require(_name(record["name"]) == path.stem, "trial name differs from its report")
    validate(record, path.parent)
    return record


def publish(variant, trial, *, archive=None, stress=(), marker=None, folder=FOLDER):
    """Remeasure each completed burst and preserve a route only once per layout."""
    name = _name(trial.name)
    report = folder / (name + ".json")
    _require(not report.exists(), f"already published {name}")
    record = _route(variant)
    record.update(name=name, schedule=_json(trial / "schedule.json"), leaf_measurements={}, stress={})
    _schedule(record)
    vectors = stimuli()
    read_ps = None
    for role, source in ROLES.items():
        if not (trial / role).exists():
            continue
        words = [word for word, _ in vectors[source]]
        burst, leaves = _measure(variant, record["schedule"], trial / role, words, read_ps, measure_only=True)
        record[role] = burst
        record["leaf_measurements"][role] = leaves
        read_ps = burst["read_ps"]
    record["read_ps"] = read_ps
    for label, path in stress:
        _require(_name(label) not in record["stress"] and label not in ROLES, "duplicate stress label")
        path = Path(path)
        words = _json(path / "meta.json")["words"]
        seed = _json(path / "results.json").get("seed")
        burst, leaves = _measure(variant, record["schedule"], path, words, read_ps,
                                 measure_only=True, directed=True, seed=seed)
        record["stress"][label] = dict(burst, leaf_measurements=leaves)
    record.update(_summary(record))
    if marker is not None:
        record["marker"] = marker
    folder.mkdir(parents=True, exist_ok=True)
    archive = Path(archive or (variant.name + ".tar.xz"))
    _require(archive.parent in (Path("."), Path("..")) and archive.name.endswith(".tar.xz"),
             "expected a route archive name relative to the evidence folder")
    if not (folder / archive).exists():
        _require(archive.parent == Path("."), "missing existing route archive")
        evidence.bundle(variant, folder / archive)
    record.update(archive=str(archive), archive_sha256=digest(folder / archive))
    record["manifest_sha256"] = _hash(record)
    validate(record, folder)
    with report.open("x") as stream:
        json.dump(record, stream, indent=2, sort_keys=True)
        stream.write("\n")
    return record


def replay(path, out, *, measure_only=False):
    """Use the archived schedule and train the read once, including on rejected trials."""
    record = read(path)
    if not measure_only:
        out.mkdir(parents=True)
        (out / "schedule.json").write_text(json.dumps(record["schedule"], indent=2) + "\n")
    _require(_json(out / "schedule.json") == record["schedule"], "changed replay schedule")
    with _unpack(path.parent / record["archive"]) as variant:
        read_ps = None
        for role in ROLES:
            if role not in record:
                break
            words = [int(word, 16) for word in record[role]["input_words"]]
            result, leaves = _measure(variant, record["schedule"], out / role, words, read_ps,
                                      measure_only=measure_only)
            _require(result == record[role] and leaves == record["leaf_measurements"][role],
                     f"replay differs in {role}")
            read_ps = result["read_ps"]
        for label, expected in record["stress"].items():
            words = [int(word, 16) for word in expected["input_words"]]
            result, leaves = _measure(variant, record["schedule"], out / "stress" / label, words, read_ps,
                                      measure_only=measure_only, directed=True, seed=expected.get("seed"))
            _require(dict(result, leaf_measurements=leaves) == expected, f"replay differs in stress {label}")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", nargs="?", const="all", metavar="NAME")
    mode.add_argument("--publish", nargs=2, type=Path, metavar=("VARIANT", "TRIAL"))
    mode.add_argument("--replay", nargs=2, metavar=("NAME", "OUT"))
    parser.add_argument("--archive", help="route archive relative to evidence/near_ns")
    parser.add_argument("--marker", type=int, help="chart marker for a passing trial")
    parser.add_argument("--stress", nargs=2, action="append", default=[], metavar=("LABEL", "BURST_DIR"))
    parser.add_argument("--measure-only", action="store_true", help="remeasure an existing replay directory")
    args = parser.parse_args()
    if args.measure_only and not args.replay:
        parser.error("--measure-only requires --replay")
    if (args.archive or args.stress or args.marker is not None) and not args.publish:
        parser.error("--archive, --stress and --marker require --publish")
    if args.check:
        paths = sorted(FOLDER.glob("*.json")) if args.check == "all" else [FOLDER / (_name(args.check) + ".json")]
        _require(paths, "no trial reports found")
        records = [read(path) for path in paths]
    elif args.publish:
        records = [publish(*args.publish, archive=args.archive, stress=args.stress, marker=args.marker)]
    else:
        name, out = args.replay
        records = [replay(FOLDER / (_name(name) + ".json"), Path(out), measure_only=args.measure_only)]
    for record in records:
        print(record["name"], record["schedule"]["period_ps"], "ps",
              "nominal", record["verdict"], record.get("failed_role", ""),
              "stress", record["stress_verdict"], "overall", record["overall_verdict"],
              "read", record["read_ps"], "ps")
        for label, burst in record["stress"].items():
            print("  stress", label, burst["verdict"], burst["errors"])
    return int(not args.check and record["overall_verdict"] in ("fail", "training"))


if __name__ == "__main__":
    raise SystemExit(main())
