"""Replay the registered electrical evidence and compare the same six input matrices."""

import argparse
import json
import math
from pathlib import Path
from shutil import copyfile

from surfing.matched_power import energy
from surfing.readout import connected, liberty, registered, replay, stress
from . import measure, recovery, run

EVIDENCE = run.HERE / "evidence"
CASES = ("dot624", "matched", "stress")
FILES = ("results.json", "pins.json", "current.iv.gz", "power.json")
read = registered.read


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n")


def materials(row, ref):
    meta = row["annotation"].copy()
    tr = meta.pop("transfer")
    base, alt, _, model, large = run.check_cells()
    includes = ref["includes_sha256"].copy()
    del includes["tight.spice"]
    includes.update(
        {"weak.spice": replay.digest(model.encode()), "drive.spice": replay.digest(large.encode())}
    )
    hashes = {
        f.stem: run.digest(f)
        for f in (run.LOGIC / "tight.json", run.WEAK / "weak.json", run.WEAK / "drive.json")
    }
    if (
        meta != ref["annotation"]
        or tr["libraries"] != hashes
        or not tr["inherited_wires"]
        or row["includes_sha256"] != includes
    ):
        raise ValueError("different route or model library")
    logic = ref["coverage"]["gates"].copy()
    plan = run.loads.plan(tr["xor3_load_ff"])
    if plan != tr["selection"] or plan["pairs"] != logic["sxor3"]:
        raise ValueError("inconsistent driver selection")
    selected = len(plan["selected_ff"])
    if selected:
        logic["sxor3"] -= selected
        logic["sxor3_drive"] = selected
    area = sum(
        n * (alt[k]["area_um2"] - base[k.removesuffix("_drive")]["area_um2"]) for k, n in logic.items()
    )
    if tr["masters"] != logic or tr["projected_area_um2"] != round(meta["cell_area_um2"] + area, 4):
        raise ValueError("wrong transferred cell count or area")


def fixture(case, row, ref, setting):
    design = "dot4" if case == "dot624" else "tile"
    bits = ref["coverage"]["receivers"]
    src = row["source"]
    tr = row["annotation"]["transfer"]
    if tr.get("frozen") != setting:
        raise ValueError("different pilot or schedule")
    k, period = (setting["cycles"], setting["period_ps"]) if setting else (3, 624)
    useful = registered.operands(design, case == "stress")
    words = useful + [useful[-1]] * 3
    stop = 200 + (len(words) - 1) * period + max(2600, 4 * period + 100)
    if (
        src != dict(rise_ps=200, period_ps=period, words=words, stop_ps=stop)
        or row["useful"] != len(useful)
        or row["cycles"] != k
        or row.get("stress", False) != (case == "stress")
        or row["data_offset_ps"] != -135
        or row["high_ps"] != 303
        or row.get("insertion_ps", 0)
        or any(
            row[key] != ref[key]
            for key in ("ngspice", "step_ps", "ramp_ps", "supply_v", "corner", "temperature_c")
        )
    ):
        raise ValueError("unmatched input sequence or timing")
    ports = row["interface"]
    observed = ports["sampled_input_ps"]
    if (
        ports["output_load_ff"] != 6
        or ports["period_ps"] != period
        or ports["port"]
        != dict(delay_ps=[0, 0], high_ps=[303, 303], low_ps=[period - 303] * 2, slew_ps=[48, 48])
        or ports["close"]["delay_ps"] != row["input"]["delay"]
        or ports["supplied_input_ps"] != [-103, period - 167]
        or not all(0 <= dt <= 5 for dt in (observed[0] + 103, period - 167 - observed[1]))
        or liberty.launch(row["input"]) != row["launch"]
    ):
        raise ValueError("different boundary conditions")
    return dict(
        name=design,
        source=src,
        pins={},
        high_ps=303,
        capture_q=[f"out{i}" for i in range(bits)],
        capture_clocks=[f"pin_xout{i}_clk" for i in range(bits)],
    )


def pilot(row, events):
    """Recover the dot's transition extrema using the flops' measured 10/90% D bands."""
    starts, ends = [], []
    roots = replay.roots(row)
    for line in row["clock"]:
        bit = line["bit"]
        delays = [
            t - r for t, r in zip(events["half"][f"pin_xout{bit}_clk"]["rise_ps"], roots, strict=True)
        ]
        windows = events["windows"][f"pin_xout{bit}_d"]
        for j, ((a, _, before), (b, after, _)) in enumerate(zip(windows[2:], windows[3:])):
            if a != b:
                starts.append((before - roots[j] - max(delays), bit, j))
                ends.append((after - roots[j] - min(delays), bit, j))
    limits = row["projection"]["transition_bounds"]
    for key, (t, bit, j) in (("start", min(starts)), ("end", max(ends))):
        stamp, *where = limits[key]
        if abs(stamp - t) > 0.001 or where != [bit, j]:
            raise ValueError("incorrect measured data transition")
    if (
        any(limits[key] != row["output"]["measured_ps"][key] for key in ("clock_slew", "data_slew"))
        or row["projection"] != measure.propose(limits)
        or not row["projection"]["proposed"]
    ):
        raise ValueError("changed timing bounds or proposed clock")


def words_checked(row, d):
    ports = row["ports"]
    delay = (row["cycles"] + 1) * d["source"]["period_ps"] + 160
    if ports["guard_ps"] != 20 or ports["read_ps"] != delay:
        raise ValueError("different registered read phase")
    for frame, shift in zip(ports["samples"], (-20, 0, 20), strict=True):
        for j, (item, word) in enumerate(zip(frame, d["source"]["words"][:-3], strict=True)):
            want = connected.run.graph.reference(d["name"], word)
            actual = int(item["high"], 16)
            unknown = int(item["unknown"], 16)
            if (
                item["time_ps"] != replay.roots(d)[j] + delay + shift
                or int(item["expected"], 16) != want
                or item["bad_bits"] != ((actual ^ want) | unknown).bit_count()
            ):
                raise ValueError("changed port sampling or reference arithmetic")
    return all(not x["bad_bits"] for frame in ports["samples"] for x in frame) and any(
        lo <= delay - 20 and delay + 20 <= hi for lo, hi in ports["common_ps"]
    )


def electrical(case, row, payload, resets, ref, setting):
    materials(row, ref)
    d = fixture(case, row, ref, setting)
    count = len(d["source"]["words"])
    events = json.loads(payload)
    if (
        replay.digest(payload) != row["events_sha256"]
        or registered.diagnostics(registered.readout(d), events) != row["clock"]
        or measure.capture(d, events, row["cycles"]) != row["output"]
    ):
        raise ValueError("different register-pin measurements")
    if case == "dot624":
        pilot(row, events)
    if (
        row["tail"]["quiet_ps"] <= 0
        or row["tx"]["failures"]
        or row["timing"]["failures"]
        or row["coverage"] != ref["coverage"]
        or row["tail"]["pins"] != ref["tail"]["pins"]
        or row["tx"]["transmitters"] != ref["tx"]["transmitters"]
        or len(row["handoffs"]) != count - 1
        or row["half_supply"]["ordered_driver_pulses"] != count * row["coverage"]["drivers"]
        or set(row["quality"]) != set(ref["quality"])
    ):
        raise ValueError("incomplete pulse coverage")
    for key, vals in row["quality"].items():
        rises = count * ref["quality"][key]["groups"]
        if (
            vals["groups"] * count != rises
            or vals["expected_rises"] != rises
            or vals["observed_rises"] != rises
            or vals["incomplete_groups"]
            or not vals["min_peak"]["volts"] >= 1.62
            or (key not in recovery.KINDS and not vals["max_reset"]["volts"] < 0.18)
        ):
            raise ValueError(f"bad pulse amplitude, timing or count at {key}")
    errors = recovery.check(row, resets)
    if not words_checked(row, d):
        errors["read"] = "no common +/-20 ps registered word"
    if not row["launch"]["passed"]:
        errors["launch"] = "negative input margin"
    if failure := registered.capture_failure(row["output"]):
        errors["capture"] = failure
    if row["errors"] != errors or row["passed"] != (not errors):
        raise ValueError("incorrect electrical verdict")
    return row


def check_case(folder, case, setting=None):
    row = read(folder / "results.json")
    ref = registered.verify("registered-dot" if case == "dot624" else "registered-tile")
    electrical(
        case, row, (folder / "pins.json").read_bytes(), read(folder / "recovery.json"), ref, setting
    )
    power = read(folder / "power.json")
    stats = energy.replay(folder, "current", dict(row, iv_sha256=power["iv_sha256"]))
    if stats["total_pj"] != row["energy_pj"] or (
        power["total_pj"] != stats["total_pj"] if case == "stress" else power["integral"] != stats
    ):
        raise ValueError("different integrated supply energy")
    return row, stats


def archive_case(work, folder, case, setting=None):
    row = read(work / "results.json")
    block = "dot" if case == "dot624" else "tile"
    model = run.design(block, row["source"]["period_ps"], stress=case == "stress")
    if setting:
        model["annotation"]["transfer"]["frozen"] = setting
    if (
        model["deck"] != (work / "run.sp").read_text()
        or run.digest(work / "run.sp") != row["deck_sha256"]
        or model["annotation"] != row["annotation"]
        or {p.name: run.digest(p) for p in work.glob("*.spice")} != row["includes_sha256"]
    ):
        raise ValueError("staged inputs differ from regenerated circuit")
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        copyfile(work / name, folder / name)
    write(folder / "recovery.json", recovery.record(work, row))
    return check_case(folder, case, setting)


def summary(row, folder):
    """Distinguish electrical vetoes from incorrect output bits."""
    output = row["output"]
    tr = row["annotation"]["transfer"]
    reads = row["ports"]["samples"]
    return dict(
        sha256={file: run.digest(folder / file) for file in (*FILES, "recovery.json")},
        passed=row["passed"],
        errors=row["errors"],
        period_ps=row["source"]["period_ps"],
        cycles=row["cycles"],
        inputs=row["useful"],
        drain=3,
        bits=row["coverage"]["receivers"] * row["useful"],
        bad_bits_per_shift=[sum(w["bad_bits"] for w in frame) for frame in reads],
        read_ps=output["read_ps"],
        common_ps=output["common_ps"],
        capture_margin_ps=output["margin_ps"],
        launch_margin_ps=row["launch"]["slack_ps"],
        tail_ps=row["tail"]["quiet_ps"],
        ordered_driver_pulses=row["half_supply"]["ordered_driver_pulses"],
        measured_pulses=sum(family["observed_rises"] for family in row["quality"].values()),
        peak_min_v=min(family["min_peak"]["volts"] for family in row["quality"].values()),
        reset_max_v=max(family["max_reset"]["volts"] for family in row["quality"].values()),
        worst_gate=row["quality"]["gates"]["max_reset"],
        worst_load=row["quality"]["logic_inputs"]["max_reset"],
        total_pj=row["energy_pj"],
        area_projection_um2=tr["projected_area_um2"],
    )


def compare(folder, cases):
    baseline = energy.check(energy.HERE)
    pipe = read(energy.HERE / "results.json")["pipe2d"]["source"]
    original = registered.verify("registered-tile-stress")
    guards = read(replay.HERE / "registered-tile-stress-guards.json")
    proof = stress.verify(original, guards)
    if original["passed"] or not all(proof["failed_gaps"].values()):
        raise ValueError("lost the 624 ps stress failure")
    dot, normal, adverse = [cases[name][0] for name in CASES]
    clock = normal["source"]["period_ps"]
    if (
        dot["errors"] != {"data_overlap": 2, "sink_overlap": 6}
        or normal["source"]["words"][:-3] != pipe["words"][:-2]
        or adverse["source"]["words"] != original["source"]["words"]
        or normal["annotation"]["transfer"]["selection"]
        != adverse["annotation"]["transfer"]["selection"]
    ):
        raise ValueError("wrong pilot control, traffic or driver choice")
    measured = cases["matched"][1]
    # Unlike the n+3 reference case, both n+2 designs also retire work in cycle 2.
    overlap = {
        name: round(sum(sample["root_intervals_pj"][2:6]) / 4, 6)
        for name, sample in (("pipe2d", baseline["pipe2d"]), ("weak", measured))
    }
    ratios = {
        name: {
            key: round(measured[key] / baseline[name][key], 6)
            for key in (
                "burst_pj_per_tile",
                "occupied_pj_per_cycle",
                "occupied_changed_pj_per_cycle",
                "occupied_mw",
            )
        }
        for name in ("pipe2d", "tile624")
    }
    rate = pipe["period_ps"] / clock
    original_pairs = read(folder / "stress" / "recovery.json")["pairs"]
    return dict(
        both_bursts_passed=normal["passed"] and adverse["passed"],
        cases={name: summary(cases[name][0], folder / name) for name in CASES},
        pilot=dot["projection"],
        original_stress=dict(
            period_ps=original["source"]["period_ps"],
            passed=False,
            errors=original["errors"],
            failed_gaps=proof["failed_gaps"],
            worst_gate=original["quality"]["gates"]["max_reset"],
            worst_load=original["quality"]["logic_inputs"]["max_reset"],
        ),
        worst_gap_on_replayed_pairs_v={
            pin: max(max(sample["volts"]) for sample in original_pairs[pin]["gaps"])
            for pin in sorted(guards["recovery"])
        },
        occupied_root_indices=baseline["occupied_root_indices"],
        occupied_changed_root_indices=baseline["occupied_changed_root_indices"],
        all_k2_overlap_pj_per_cycle=overlap,
        matched_supply={**{k: baseline[k] for k in ("pipe2d", "tile624")}, "weak": measured},
        weak_over=ratios,
        rate=dict(
            pipe2d_ps=pipe["period_ps"],
            weak_ps=clock,
            weak_over_pipe2d=round(rate, 6),
            equal_rate_lanes=math.ceil(rate),
            equal_rate_period_per_lane_ps=math.ceil(rate) * clock,
            equal_rate_estimated_pipe2d_mw=round(
                1000 * baseline["pipe2d"]["occupied_pj_per_cycle"] / clock, 6
            ),
        ),
    )


def audit(folder=EVIDENCE, archive=None):
    cases = {}
    setting = None
    for name in CASES:
        if archive:
            result = archive_case(archive / name, folder / name, name, setting)
        else:
            result = check_case(folder / name, name, setting)
        if name == "dot624":
            setting = dict(
                pilot_sha256=run.digest(folder / name / "results.json"),
                **result[0]["projection"]["proposed"],
            )
        cases[name] = result
    return compare(folder, cases)


def check(folder=EVIDENCE):
    result = audit(folder)
    if result != read(folder / "comparison.json"):
        raise ValueError("changed power comparison")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="record the three completed transients")
    parser.add_argument("--out", type=Path, default=EVIDENCE)
    options = parser.parse_args()
    if options.archive:
        write(options.out / "comparison.json", audit(options.out, options.archive))
    result = check(options.out)
    print(json.dumps(result, indent=2))
    raise SystemExit(int(not result["both_bursts_passed"]))
