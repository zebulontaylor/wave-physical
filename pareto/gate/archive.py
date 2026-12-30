"""Reduce fetched CAE logs to auditable depth results, including failed captures."""

import argparse
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re

from check_depth import _words, check, filled, pins
from preflight import BUILD, HERE, ROOT, directory, read, require
from screen import digest, dump

RESULTS = HERE / "results"


def pulse(logs, key, period, name, launch, rise_offset_fs):
    """Locate a pulse by its time from the corresponding source edge in both runs."""
    first = pins.FIRST_SOURCE_FS + launch * period * 1000 + rise_offset_fs
    events = []
    for line in (logs / (key + "_probe.log")).read_text().splitlines():
        _, time, pin, value = line.split()
        if first <= int(time) < first + period * 1000:
            events.append((int(time), pin, int(value)))
    rises = [t for t, pin, v in events if pin == name + "/A" and v == 1]
    rise = rises[0]
    require(rise == first, "probe edge differs from the paired launch")
    fall = next(t for t, pin, v in events if t > rise and pin == name + "/A" and not v)
    edges = [t for t, pin, v in events if rise < t < rises[1] and pin == name + "/X" and v == 1]
    sdf = (logs / "tt.sdf").read_text()
    match = re.search(r"\(INSTANCE " + name + r"\)\s+\(DELAY\s+\(ABSOLUTE\s+"
                      r"\(IOPATH A X \([0-9.]+:[0-9.]+:(\d+\.\d{6})\)", sdf)
    require(match, "missing measured buffer delay")
    delay = int(match[1].replace(".", ""))
    require(edges == ([rise + delay] if fall - rise > delay else []), "unexpected pulse propagation")
    return dict(instance=name, launch=launch, high_fs=fall-rise, delay_fs=delay, margin_fs=fall-rise-delay,
                rise_fs=rise, fall_fs=fall, output_rise_fs=edges[0] if edges else None)


def failure(logs, key, info, case, clocks):
    """Check the first recorded Q failure against the launch and the preceding D event."""
    error = case["first_bad_launch"]
    require(error, f"{key}: need a concrete failed launch")
    match = re.search(r"Launch (\d+) output (\d+) Q=([01xz]) expected=([01]) on edge (\d+) at (\d+) fs",
                      error["reason"])
    require(match, f"{key}: missing receiver Q failure")
    launch, bit, q, expected, edge, clock = match.groups()
    index, bit, clock = int(launch), int(bit), int(clock)
    name = info["captures"][bit]
    word = (logs / (key + "_stimulus.log")).read_text().splitlines()[index].split()
    require(word[2] == launch and expected == str((pins.reference(info["top"], int(word[3], 16)) >> bit) & 1)
            and q != expected and int(edge) == index + case["expected_latency"]
            and error["index"] == index and error["pin"] == name
            and clock == pins.FIRST_SOURCE_FS + clocks[name] + int(edge) * case["period_ps"] * 1000,
            "failure differs from arithmetic or local clock")
    lines = (logs / f"{key}_bit{bit}_events.log").read_text().splitlines()
    require(f"C {clock} {index} {expected}" in lines, "missing failed capture")
    changes = [(int(t), value) for kind, t, value in
               (line.split() for line in lines if line.startswith("D "))]
    before = [(t, v) for t, v in changes if t < clock]
    after = [(t, v) for t, v in changes if t >= clock]
    require(q == (before[-1][1] if before else "x"), "Q differs from D before the reported edge")
    return dict(edge=int(edge), bit=bit, pin=name + "/D", time_fs=clock,
                actual=q, expected=expected, input_hex=word[3],
                last_change_fs=before[-1][0] if before else None, next_change_fs=after[0][0] if after else None)


def capture(logs):
    export = Path((logs / "inputs.sha256").read_text().split()[1]).parent.name
    gate = directory(export)
    info = read(logs / "manifest.json")
    depth = info["depth"]
    route = ROOT / info["route"]
    require(digest(route / "trial.json") == depth["trial_sha256"], "changed trial")
    results = check(gate, logs)
    require(results == read(logs / "pin_checks.json"), "saved checks disagree with raw logs")
    summary = (logs / "summary.log").read_text()
    passed = all(c["passed"] for c in results.values())
    code = 0 if passed else 3
    require("VCS Y-2026.03_Full64  top gate_tb" in summary and f"Regression exit code {code}\n" in summary
            and f"Log transfer exit code 0, validation exit code {int(not passed)}" in summary,
            "unexpected compiler, transport or status")
    for tag, period, k in read(logs / "cases.json"):
        key = f"{tag}_{period}"
        case = results[key]
        case.update(tag=tag, period_ps=period, input_timing=depth["launch"][key])
        case["matched_words"] = case["words"] if case["passed"] else case["first_bad_launch"]["index"]
        if not case["passed"]:
            clocks = pins.clock_insertions((logs / (tag + ".sdf")).read_text(),
                                           info["launches"] + info["captures"])
            case["failure_details"] = failure(logs, key, info, case, clocks)
            lines = (logs / (key + ".log")).read_text().splitlines()
            case["fill"] = filled(lines, info, clocks, period * 1000, k)
        if (depth["trial"] == "tile_k3" and key in {"tt_2028", "tt_2030"} and not depth["phase_ps"]
                and depth.get("probes") == ["wp_delay_99_0/A", "wp_delay_99_0/X"]):
            case["pulse"] = pulse(logs, key, period, "wp_delay_99_0", 1931, 4124662)
        if (depth["trial"] == "tile_k3b" and key in {"tt_1477", "tt_1478"} and depth["phase_ps"] == -530
                and depth.get("probes") == ["wp_delay_150_0/A", "wp_delay_150_0/X"]):
            case["pulse"] = pulse(logs, key, period, "wp_delay_150_0", 6217, 3801374)
    files = {p.name: digest(p) for p in sorted(logs.iterdir())
             if p.name != "connect.log" and p.suffix in (".log", ".json", ".sha256")}
    extra = {}
    if depth["phase_ps"]:
        extra.update(synthetic_source=depth["synthetic_source"], base_sdf_sha256=depth["base_sdf_sha256"])
    if depth.get("drive_launch"):
        extra.update(drive="launch0")
    for field in ("high_ps", "directed", "directed_sha256"):
        if field in depth:
            extra[field] = depth[field]
    return dict(**extra, trial=depth["trial"], trial_sha256=depth["trial_sha256"], export=export,
                top=info["top"], nominal_depth=depth["nominal"], phase_ps=depth["phase_ps"],
                area_um2=depth["area_um2"], stage_widths=depth["stage_widths"], windows=depth["windows"],
                run=logs.name, exit_code=code, compiler="Y-2026.03_Full64", cases=results,
                sources=info["sha256"], route_sha256=info["source_sha256"], log_sha256=files)


@lru_cache(maxsize=16)
def alternate_mismatches(seed, directed):
    words = _words("tiledcompact_wave", 64, 10000, int(seed, 16))
    words[16:16+len(directed)] = [int(value, 16) for value in directed]
    values = [pins.reference("tiledcompact_wave", word) for word in words]
    return sum(a != b for a, b in zip(values, values[1:]))


def verify(record):
    """Check the saved trial identity, edge coverage and control without a CAE checkout."""
    h = record["log_sha256"]
    widths = record["stage_widths"]
    k0 = record["nominal_depth"]
    wave = record["top"] == "tiledcompact_wave"
    require((record["phase_ps"] != 0) == ("synthetic_source" in record)
            and record.get("drive", "capture0") in ("capture0", "launch0")
            and record["compiler"] == "Y-2026.03_Full64"
            and widths[0] == 64 and widths[-1] == 40 and len(widths) == (2 if wave else k0 + 1)
            and record["cases"] and record["sources"]["routed.v"] == record["route_sha256"]["routed.v"],
            "bad depth, sources or boundary")
    for key, case in record["cases"].items():
        k = case["expected_latency"]
        period = case["period_ps"] * 1000
        words = case["words"]
        fill = case["fill"]
        if record["phase_ps"]:
            require(record["base_sdf_sha256"][case["tag"]] != case["annotation"]["sdf_sha256"]
                    and wave and abs(record["phase_ps"]) * 1000 < period, "missing synthetic offset")
        if "high_ps" in record:
            require(0 < record["high_ps"] * 1000 < period, "bad source high time")
        directed = tuple(record.get("directed", []))
        if "directed" in record:
            require(1 <= len(directed) <= 9984 and all(re.fullmatch("[0-9a-f]{16}", w) for w in directed)
                    and record["directed_sha256"] in {sha256((sep.join(directed) + suffix).encode()).hexdigest()
                                                       for sep in ("\n", "\r\n") for suffix in ("", sep)},
                    "invalid directed sequence")
        launch = case["input_timing"]
        checked_period = case["period_ps"] if "anchor" in launch else case["period_ps"] // 2 * 2
        require(launch["period_ps"] == checked_period and launch["uncertainty_ps"] == 20
                and launch["passed"] and launch["launch_bits"] == 64 and launch["checked_edges"] == 128
                and all(launch["worst"][s][s + "_slack_fs"] > 0 for s in ("setup", "hold")),
                "invalid input timing")
        require(key == f"{case['tag']}_{case['period_ps']}" and words == 10000
                and case["seed"] == "0xd1b54a32d192ed03" and 1 <= k <= 16
                and case["annotation"]["flops"] == sum(widths) and len(fill["last_launch_q_fs"]) == k
                and fill["first_capture_fs"] - fill["last_launch_q_fs"][-1] == fill["overlap_fs"]
                and case["input_timing"]["sdf_sha256"] == case["annotation"]["sdf_sha256"]
                and case["sha256"].items() <= h.items(), "inconsistent depth or coverage")
        if case["passed"]:
            require(not case["first_bad_launch"] and case["matched_words"] == words
                    and h[key + "_stimulus.log"] == case["stimulus_sha256"]
                    and case["other_epoch_mismatches"] == alternate_mismatches(case["seed"], directed)
                    and len(case["pins"]) == 40 and {pin["bit"] for pin in case["pins"].values()} == set(range(40)),
                    "wrong stimulus, launch index or output coverage")
            require([r["flops"] for r in case["midpoints"]] == widths[1:-1], "incomplete midpoint banks")
            for row in case["midpoints"]:
                require(row["captures"] == words * row["flops"] and
                        min(row[k]["slack_fs"] for k in ("setup", "hold")) >= 0, "midpoint timing")
            first = []
            for pin in case["pins"].values():
                t = pins.FIRST_SOURCE_FS + pin["insertion_fs"] + k * period
                require(pin["captures"] == words and pin["first_capture_fs"] == t
                        and pin["last_capture_fs"] == t + (words - 1) * period
                        and key + f"_bit{pin['bit']}_events.log" in h, "receiver timing")
                first.append(t)
            require(min(first) == fill["first_capture_fs"], "bad first receiver time")
        else:
            failure_row = case["failure_details"]
            require(case["matched_words"] == case["first_bad_launch"]["index"] == failure_row["edge"] - k
                    and failure_row["actual"] != failure_row["expected"], "missing negative control")
        if "pulse" in case:
            row = case["pulse"]
            require(row["high_fs"] == row["fall_fs"] - row["rise_fs"] and
                    row["margin_fs"] == row["high_fs"] - row["delay_fs"] and
                    row["output_rise_fs"] == (row["rise_fs"] + row["delay_fs"] if row["margin_fs"] > 0 else None),
                    "inconsistent pulse evidence")
    require(record["exit_code"] == (0 if all(c["passed"] for c in record["cases"].values()) else 3),
            "unexpected simulation status")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="*", help="retrieved run directories under build/vcs")
    args = parser.parse_args()
    if args.runs:
        RESULTS.mkdir(exist_ok=True)
        for run in args.runs:
            require(Path(run).name == run and run.startswith("run."), "use a run directory basename")
            record = capture(BUILD / "vcs" / run)
            verify(record)
            out = RESULTS / (record["export"] + ".json")
            require(not out.exists() or read(out) == record, "refusing to replace earlier evidence")
            dump(out, record)
            print(out, flush=True)
    else:
        files = sorted(RESULTS.glob("*.json"))
        require(files, "no saved gate results")
        for path in files:
            verify(read(path))
        print(f"PASS {len(files)} saved depth experiments")


if __name__ == "__main__":
    main()
