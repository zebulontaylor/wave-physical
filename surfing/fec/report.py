"""Archive compiler measurements and replay launch, rail, capture and overlap checks."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from surfing.compile import emit
from surfing.compile_io import bench, check, schedule
from surfing.registered_pvt import limits
from surfing.readout import registered
from . import activity, forney, streams
from .streams import HERE, TOPS, digest, read, require

ROUTES = HERE.parent / "compile_io" / "evidence" / "routes"
CASES = HERE / "measurements"


def canonical(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def write(path, content, *, compact=False):
    options = dict(separators=(",", ":")) if compact else dict(indent=2)
    path.write_text(json.dumps(content, sort_keys=True, **options) + "\n")


def source(top):
    if top in forney.POWERS:
        return forney.check(top, read(forney.EVIDENCE))
    return streams.check(top, read(HERE / "stream.json"))


def have_activity(row):
    """Reject broken pulse streams. A bad external launch or read can still leave valid pulses."""
    return set(row["errors"]).issubset({"capture", "read", "input", "launch"}) and "events_sha256" in row


def archive(run, out):
    info, src = read(run / "run.json"), run / "registered"
    top = info["design"]["top"]
    require((top in TOPS or top in forney.POWERS) and run.name.isidentifier(), "unknown graph or run name")
    g, _ = source(top)
    require(read(run / "logic" / f"{top}.json") == g and info["graph_sha256"] == canonical(g),
            "different compiled logic")
    write(out / "design.json", info["design"])
    if (run / "policy.json").is_file():
        policy = read(run / "policy.json")
        require(digest(run / "policy.json") == info["policy_sha256"], "different compiler policy")
        write(out / "settings.json", policy["settings"])
    archive_trials(src, out, g)


def archive_trials(src, out, g):
    """Save a registered schedule and reduce each complete pulse stream to events."""
    plan = read(src / "schedule.json")
    copyfile(src / "schedule.json", out / "schedule.json")
    if plan["selected"]:
        copyfile(src / "frozen.json", out / "frozen.json")
    for record in [*plan["trials"], plan["holdout"]]:
        if not record:
            continue
        a, b = src / record["path"], out / record["path"]
        b.mkdir()
        row = read(a / "results.json")
        require(digest(a / "run.sp") == row["deck_sha256"], "different SPICE deck")
        for file in ("results.json", "pins.json"):
            if (a / file).exists():
                copyfile(a / file, b / file)
        if have_activity(row):
            write(b / "activity.json", activity.observe(g, row, a / "trace.raw"), compact=True)


def pins_check(row, events, count):
    bits = range(count)
    d = dict(row, capture_q=[f"out{i}" for i in bits],
             capture_clocks=[f"pin_xout{i}_clk" for i in bits],
             pins=dict(q=[f"pin_xout{i}_d" for i in bits],
                       outputs=[[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in bits]))
    try:
        bank = check.capture(d, events)
    except ValueError as exc:
        require("output" not in row and str(exc) == row["errors"]["capture"],
                "different capture failure")
    else:
        require(bank == row["output"] and registered.capture_failure(bank) == row["errors"].get("capture"),
                "different capture measurements")


def ports(row, useful):
    require(len(row["port_samples"]) == 3, "missing fixed read or guards")
    for samples, offset in zip(row["port_samples"], [-20, 0, 20], strict=True):
        for j, (sample, (_, answer)) in enumerate(zip(samples, useful, strict=True)):
            expected_time = row["source"]["rise_ps"] + j*row["source"]["period_ps"] + row["read_ps"] + offset
            require(sample["time_ps"] == expected_time and not sample["bad_bits"]
                    and int(sample["unknown"], 16) == 0
                    and answer == int(sample["expected"], 16) == int(sample["high"], 16),
                    "wrong registered result or read time")


def read_trial(path, g, vectors, record, design, corner="tt"):
    row = read(path / "results.json")
    require(digest(path / "results.json") == record["results_sha256"], "different trial report")
    require(all(record[key] == row[key] for key in (
        "passed", "errors", "graph_sha256", "cycles", "read_ps", "read_delay_ps",
        "samples_sha256", "deck_sha256")), "different trial or control")
    vdd, temp, _, step = emit.CORNERS[corner]
    require(canonical(g) == row["graph_sha256"] and g["name"] == row["name"]
            and row["corner"] == corner and row["supply_v"] == vdd
            and row["temperature_c"] == temp and row["step_ps"] == step
            and row["profile"] == design["profile"] == "weak", "different hardware")
    rc = row["annotation"]
    require(rc["output_load_ff"] == 6 and rc["cells"] == design["physical_cells"]
            and rc["cell_area_um2"] == design["cell_area_um2"], "different loading or cell count")
    if rc["mode"] == "extracted":
        route = read(ROUTES / (rc["route"] + ".json"))
        require(rc["coupled"] and route["router_violations"] == 0
                and dict(route["annotation"], output_load_ff=6) == rc, "wrong SPEF")
    else:
        require(rc["mode"] == "estimated" and not rc["coupled"], "unknown wire model")

    src = row["source"]
    period, k = src["period_ps"], row["cycles"]
    n, drain = len(vectors), max(k, 3, (g["depth"] + 3) // 4)
    expected = vectors + [vectors[-1]] * drain
    require(row["useful"] == n and list(zip(src["words"], row["expected"], strict=True)) == expected,
            "different operands or drain")
    require(period == record["period_ps"] and row["high_ps"] == src["high_ps"] == period // 2
            and row["read_ps"] == k*period + row["read_delay_ps"]
            and row["data_offset_ps"] == record["phase_ps"], "different clock")
    if "transition_bounds" in record:
        require(schedule.windows(row, record["transition_bounds"]) == record["period_ranges"],
                "different transition ranges")
    qualified = dict(record)
    schedule.qualify(qualified, row, True)
    require(qualified == record and row["passed"] == (not row["errors"]), "different verdict")
    info = dict(qualified=record["qualified"], errors=row["errors"], results_sha256=record["results_sha256"],
                period_ps=period, high_ps=row["high_ps"], k=k, phase_ps=row["data_offset_ps"],
                fixed_read_ps=row["read_ps"], step_ps=row["step_ps"], energy_pj=row["energy_pj"])
    if "input" in row:
        require(limits.launch(corner, row["input"], period) == row["launch"], "different launch budget")
        info["launch_ps"] = row["launch"]["slack_ps"]
    if "events_sha256" in row:
        require(digest(path / "pins.json") == row["events_sha256"], "different measured pins")
        events = read(path / "pins.json")
        pins_check(row, events, len(g["outputs"]))
    if "output" in row:
        info["capture_ps"] = row["output"]["margin_ps"]
    if have_activity(row):
        info["activity_sha256"] = digest(path / "activity.json")
        pulses = read(path / "activity.json")
        info.update(activity.replay(g, row, pulses, events))
    if not row["passed"]:
        return row, info
    require(have_activity(row), "missing core pulse events")
    info["visibility"] = activity.visibility(row, pulses, events)
    require(row["drivers"]["passed"] and row["launch"]["passed"] and row["output"]["passed"]
            and row["tail"]["quiet_ps"] > 0, "unqualified launch, driver, capture or tail")
    ports(row, vectors)
    coverage = row["coverage"]
    require(Counter(x["op"] for x in g["nodes"]) == coverage["gates"]
            and coverage["receivers"] == 10 and coverage["q_bits"] == len(expected)*10
            and coverage["launches"] == len(expected), "insufficient coverage")
    require(set(row["quality"]) == {"gates", "logic_inputs", "receiver_inputs",
                                    "taps", "timing", "transmitters"}, "missing rail group")
    for group in row["quality"].values():
        require(group["observed_rises"] == group["expected_rises"] > 0
                and not group["incomplete_groups"]
                and group["min_peak"]["volts"] >= round(0.9*vdd, 5)
                and group["max_reset"]["volts"] < round(0.1*vdd, 5),
                "missing, weak or uncleared pulse")
    # Slew ceilings round measured values up to select timing tables. The
    # distance to the next rounded bin is not a setup or hold margin.
    info["min_width_ps"] = min(group["width_ps"][0] for group in row["quality"].values())
    info["min_slack_ps"] = min(*info["launch_ps"].values(),
                               *(info["capture_ps"][key] for key in ("setup", "hold", "high", "low")))
    info["two_steps_clear"] = min(info["min_slack_ps"], info["min_width_ps"],
                                  info["min_full_swing_ps"]) >= 2*step
    info["min_peak"] = min((x["min_peak"] for x in row["quality"].values()), key=lambda x:x["volts"])
    info["max_reset"] = max((x["max_reset"] for x in row["quality"].values()), key=lambda x:x["volts"])
    return row, info


def compare(folder, corner="tt", period=None):
    design, plan = read(folder / "design.json"), read(folder / "schedule.json")
    top = design["top"]
    g, vectors = source(top)
    require(plan["balance"] and plan["corner"] == corner, "unexpected selection policy")
    require(design["depth"] == g["depth"] and design["logic_cells"] == len(g["nodes"])
            and design["launch_rail_pairs"] == len(g["inputs"]), "wrong logic size")
    if (folder / "settings.json").is_file():
        settings = read(folder / "settings.json")
        require(settings["corner"] == corner and settings["registered"] and settings["balance"]
                and settings["weak"] and settings["auto"], "wrong registered compiler settings")
        if period is not None:
            require(period == (settings["period"] or emit.PERIOD_PS[corner]), "wrong initial hint")
        period = settings["period"]
    trials = {}
    tried = []
    initial = emit.PERIOD_PS[corner] if period is None else period
    candidate = schedule.setting(initial, 2, phase_ps=bench.default_phase(corner, initial))
    for i, rec in enumerate(plan["trials"]):
        name = f"trial-{i}"
        require(name == rec["path"] and candidate
                and all(rec[k] == v for k,v in candidate.items()), "unexpected schedule change")
        row, trials[name] = read_trial(folder / name, g, vectors["train"], rec, design, corner)
        tried.append(candidate)
        if i < len(plan["trials"]) - 1:
            require(not rec["qualified"], "qualified training repeated")
            proposals = schedule.proposals(row, row, rec["period_ranges"], balance=True)
            candidate = next((x for x in proposals if x not in tried), None)
    require(bool(plan["selected"]) == rec["qualified"], "wrong selection")
    if plan["selected"]:
        lock = folder / "frozen.json"
        require(plan["selected"] == candidate and digest(lock) == plan["frozen_sha256"]
                and read(lock) == dict(schedule=candidate, training=rec, corner=corner,
                                       annotation=row["annotation"]), "training changed after freeze")
    held = plan["holdout"]
    if held:
        require(plan["selected"] and held["path"] == "holdout"
                and all(held[k] == v for k,v in candidate.items()), "holdout used a different clock")
        other, trials["holdout"] = read_trial(folder / "holdout", g, vectors["holdout"], held, design, corner)
        for key in ("cells", "includes_sha256", "annotation"):
            require(row[key] == other[key], "holdout used different hardware")
    require(plan["passed"] == (not plan["errors"]) == (held or rec)["qualified"],
            "inconsistent verdict")
    rc = row["annotation"]
    return dict(design=design, schedule_sha256=digest(folder / "schedule.json"),
                initial_period_ps=initial,
                coupled=rc["coupled"], route=rc.get("route"), spef_sha256=rc.get("spef_sha256"),
                selected=plan["selected"], verified=bool(held and plan["passed"]), trials=trials)


def summary():
    return {p.name: compare(p) for p in sorted(CASES.iterdir()) if p.is_dir()}


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--archive", type=Path, help="save a new registered surf_block.py run")
    mode.add_argument("--compare", type=Path, help="verify a replay with the same run directory name")
    args = parser.parse_args()
    run = args.archive or args.compare
    if run:
        with TemporaryDirectory(dir=HERE) as scratch:
            folder = Path(scratch) / run.name
            folder.mkdir()
            archive(run, folder)
            result = compare(folder)
            if args.archive:
                CASES.mkdir(exist_ok=True)
                folder.rename(CASES / run.name)
            else:
                require(result == compare(CASES / run.name), "different replay measurements")
    records = summary()
    path = HERE / "summary.json"
    if args.archive:
        write(path, records)
    require(records and records == read(path), "stale physical summary")
    for name, row in records.items():
        for trial, outcome in row["trials"].items():
            print(name, trial, "qualified" if outcome["qualified"] else "rejected",
                  "period", outcome["period_ps"], "phase", outcome["phase_ps"],
                  "occupied pJ", outcome.get("occupied_pj"),
                  "internal overlap", outcome.get("coincident_internal_pairs"))
    print("Matched", len(records), "archived runs")


if __name__ == "__main__":
    main()
