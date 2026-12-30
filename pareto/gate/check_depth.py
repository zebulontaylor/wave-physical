"""Independently check K-cycle arithmetic, local clock phases and D apertures."""

import argparse
from hashlib import sha256
from pathlib import Path
import sys

from preflight import ROOT, directory, read, require
from phase import aperture, shifted
from prepare_depth import bench
from gate import check as pins
from screen import digest, dump

sys.path.insert(0, str(ROOT.parent / "wave-eda/replay"))
from cases import _words


def filled(lines, info, clocks, period_fs, k):
    """Compare the final launch Q during fill to the first capture clock."""
    events = {}
    for line in lines:
        if not line.startswith("FILL "):
            continue
        bit, index, time, level = map(int, line.split()[1:])
        require(0 <= bit < 64 and 0 <= index < k and level == index % 2
                and (bit, index) not in events, f"bad launch Q transition {line}")
        edge = pins.FIRST_SOURCE_FS + clocks[info["launches"][bit]] + index * period_fs
        require(edge < time < edge + 9 * period_fs // 10, f"unexpected launch Q time {line}")
        events[bit, index] = time
    require(len(events) == k * 64, f"expected {k * 64} launch Q changes during fill")
    first = pins.FIRST_SOURCE_FS + min(clocks[p] for p in info["captures"]) + k * period_fs
    last = [max(events[bit, i] for bit in range(64)) for i in range(k)]
    return dict(last_launch_q_fs=last, first_capture_fs=first, overlap_fs=first - last[-1])


def intermediates(lines, info, clocks, rows, uncertainty, period_fs):
    """Reconcile the reduced per-flop aperture reports with the full SDF clock tree."""
    names = info["middles"]
    stages = info["depth"]["middle_stages"]
    words = info["words"]
    reports = {}
    for line in lines:
        if not line.startswith("MID "):
            continue
        index, first, last, count, setup, hold = map(int, line.split()[1:])
        require(0 <= index < len(names), f"bad midpoint index {index}")
        name = names[index]
        require(name not in reports and min(setup, hold) >= 0, f"bad midpoint slack at {name}")
        require(first == pins.FIRST_SOURCE_FS + clocks[name] and count == words
                and last == first + (words + stages[index] - 1) * period_fs,
                f"unexpected midpoint edges at {name}")
        margins = [rows[f"{name}/D:{edge}"]["hold_ps"] + uncertainty for edge in ("rise", "fall")]
        require(1000 * max(margins) < 9 * period_fs // 10, f"short hold observation at {name}")
        reports[name] = (setup, hold)
    require(set(names) == reports.keys(), "incomplete midpoint coverage")
    result = []
    widths = info["depth"]["stage_widths"][1:-1]
    require(len(names) == len(stages) and all(1 <= age <= len(widths) for age in stages),
            "midpoint age outside the stage map")
    for i, width in enumerate(widths, 1):
        bank = [name for name, stage in zip(names, stages) if stage == i]
        require(len(bank) == width, f"stage {i} width differs from mapped cut")
        # Two waves can share a section. There is no physical bank on the intervening edge.
        if not width:
            continue
        record = dict(stage=i, flops=width, captures=width * words)
        for side, idx in (("setup", 0), ("hold", 1)):
            slack, pin = min((reports[name][idx], name) for name in bank)
            require(slack < 2**63 - 1, f"no observed {side} transitions in stage {i}")
            record[side] = dict(pin=pin + "/D", slack_fs=slack)
        result.append(record)
    return result


def stimulus_hash(info, clocks, period_fs):
    """Generate all input rows independently of VCS, including absolute drive times."""
    # The replay library names its 64-bit tiled pattern after the wave top.
    # Give both variants that pattern, including the 16 opposing transitions.
    words = _words("tiledcompact_wave", 64, info["words"], int(info["seed"], 16))
    for i, value in enumerate(info["depth"].get("directed", []), 16):
        words[i] = int(value, 16)
    values = [pins.reference(info["top"], word) for word in words]
    bank = "launches" if info["depth"].get("drive_launch") else "captures"
    first = pins.FIRST_SOURCE_FS + clocks[info[bank][0]]
    expected = sha256()
    for i, (word, answer) in enumerate(zip(words, values)):
        time = 1000 if not i else first + (i - 1) * period_fs + period_fs // 2
        expected.update(f"W {time} {i} {word:016x} {answer:010x}\n".encode())
    mismatches = sum(a != b for a, b in zip(values, values[1:]))
    return expected.hexdigest(), mismatches


def check(folder, logs):
    info = read(folder / "manifest.json")
    timing = read(folder / "timing.json")
    pins.validate(timing)
    names = info["launches"] + info["middles"] + info["captures"]
    widths = info["depth"]["stage_widths"]
    require(info["words"] == 10000 and len(info["launches"]) == widths[0] == 64
            and len(info["captures"]) == widths[-1] == 40 and len(set(names)) == sum(widths) == len(names)
            and info["check_launch_clocks"],
            "expected complete compact tile banks")
    cases = pins.gate_cases(folder / "cases.json", max_latency=16)
    hashes = {f: digest(folder / f) for f in ("manifest.json", "timing.json", "cases.json")}
    for f in ("inputs.sha256", "checks.sha256"):
        require((logs / f).is_file(), f"missing CAE {f}")
    pins.check_hashes(logs, info, hashes, cases)
    require(digest(folder / "gate_tb.sv") == info["sha256"]["gate_tb.sv"] ==
            sha256(bench(folder.name, info, timing, folder).encode()).hexdigest(), "bench differs from generated source")
    reports = {}
    for tag, period, k in cases:
        key = f"{tag}_{period}"
        result = dict(top=info["top"], expected_latency=k, seed=info["seed"], words=info["words"],
                      sha256=hashes, passed=True, first_bad_launch=None, pins={})
        reports[key] = result
        try:
            period_fs = period * 1000
            coverage = info["annotation"][tag]
            result["annotation"] = coverage
            pins.check_annotation(logs, tag, coverage, len(names))
            corner, = [c for c in timing["corners"] if c["name"].startswith(tag + "_")]
            rows = {r["name"]: r for r in corner["endpoints"]}
            expected = {f"{p}/D:{edge}" for p in names[64:] for edge in ("rise", "fall")}
            require(rows.keys() == expected, "missing intermediate or destination timing")
            path = folder / (tag + ".sdf")
            require(digest(path) == coverage["sdf_sha256"], "SDF differs from gate export")
            depth = info["depth"]
            source = directory(depth.get("synthetic_source", depth["trial"]))
            if depth["phase_ps"]:
                raw = source / path.name
                require(digest(raw) == depth["base_sdf_sha256"][tag]
                        and path.read_text() == shifted(raw.read_text(), info, depth["phase_ps"]),
                        "synthetic SDF differs from the exact requested shift")
            else:
                require(digest(source / path.name) == coverage["sdf_sha256"], "changed route propagation SDF")
            # The first fixed capture0 fixtures conservatively used an even period
            # for the input margin. Their receiver and stimulus times use the full T.
            legacy = "anchor" not in depth["launch"][key]
            launch = aperture(source, tag, period - period % 2 if legacy else period, info, path.read_text())
            if legacy:
                require(not depth.get("drive_launch"), "missing launch reference")
                launch.pop("anchor")
            require(launch == depth["launch"][key] and launch["passed"], "input aperture mismatch")
            clocks = pins.clock_insertions(path.read_text(), names)
            uncertainty = timing["uncertainty_ps"]
            drive = clocks[info["launches"][0]] if depth.get("drive_launch") else None
            pins.check_case(logs, key, period, k, info, rows, uncertainty, clocks, result,
                            drive_clock_fs=drive)
            if not result["passed"]:
                continue
            lines = (logs / (key + ".log")).read_text().splitlines()
            result["midpoints"] = intermediates(lines, info, clocks, rows, uncertainty, period_fs)
            result["fill"] = filled(lines, info, clocks, period_fs, k)
            expected_sha, count = stimulus_hash(info, clocks, period_fs)
            require(digest(logs / (key + "_stimulus.log")) == expected_sha,
                    "stimulus differs from seeded arithmetic")
            marker = (f"PASS gate_tb period_ps={period} expect_cycles={k} "
                      f"checked={info['words']} other_epoch_mismatches={count}")
            require(count > 0 and [x for x in lines if x.startswith("PASS gate_tb ")] == [marker],
                    f"expected {count} mismatches at latency {k-1}")
            result.update(other_epoch_mismatches=count, stimulus_sha256=expected_sha)
        except (OSError, TypeError, KeyError, IndexError, ValueError) as exc:
            pins.record_error(result, str(exc))
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    try:
        reports = check(args.trial, args.logs)
    except (OSError, TypeError, KeyError, ValueError) as exc:
        reports = {"trial": dict(passed=False, errors=[str(exc)])}
    dump(args.logs / "pin_checks.json", reports)
    for key, report in reports.items():
        if report["passed"]:
            print(f"PASS {key} K={report['expected_latency']} 40 pins × 10000 captures, "
                  f"last fill Q leads first capture by {report['fill']['overlap_fs']} fs")
        else:
            print(f"FAIL {key} {report.get('first_bad_launch') or report['errors'][0]}")
    return int(any(not report["passed"] for report in reports.values()))


if __name__ == "__main__":
    sys.exit(main())
