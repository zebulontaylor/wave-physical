"""Run the selected two-cycle settings against a routed gate export on CAE."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
import sys

from gate import check, launch, trial
from calibration import autotune
from timing.window import integer, solve


ROOT = trial.ROOT
LAB = ROOT.parent / "wave-lab"
EDGES = ("launch_rise_ps", "launch_fall_ps", "capture_rise_ps", "capture_fall_ps")
LEAF = re.compile(r"(\(INTERCONNECT \S+ (\w+)/CLK )\(([^()]+)\) \(([^()]+)\)\)")


def selected(settings, corners):
    """Use the controller entries when present, otherwise the per-corner operating points."""
    if settings.get("capture_cycles", 2) != 2:
        raise ValueError("expected a two-cycle selection")
    scenarios = settings["scenarios"]
    entries = settings.get("entries", [])
    by_tag = {row["tag"]: row for row in entries}
    if entries and (len(by_tag) != len(entries) or set(by_tag) != set(scenarios)):
        raise ValueError("incomplete or repeated controller entries")
    points = {}
    for tag in corners or autotune.CORNERS:
        if tag in points:
            raise ValueError(f"{tag}: duplicate corner")
        point = scenarios[tag]["point"]
        if point is None:
            if corners:
                raise ValueError(f"{tag}: no selected setting")
            continue
        if entries and any(by_tag[tag][key] != point[key] for key in ("period_ps", "code", "phase_ps")):
            raise ValueError(f"{tag}: controller entry disagrees with selected setting")
        period, code, phase = point["period_ps"], point["code"], point["phase_ps"]
        integer(period, "period_ps", 2)
        integer(phase, "phase_ps")
        if code is not None:
            integer(code, "code", 0)
        if period % 2 or (code is None and phase != 0) or not -period <= 2 * phase < period:
            raise ValueError(f"{tag}: invalid period or phase")
        points[tag] = dict(period_ps=period, code=code, phase_ps=phase)
    if not points:
        raise ValueError("no selected operating points")
    return points


def offsets(point, tag, strobe):
    """Check the selected phase against the two characterized clock outputs."""
    code, period = point["code"], point["period_ps"]
    if code is None:
        return dict.fromkeys(EDGES, 0)
    row = strobe["corners"][tag]["codes"][code]
    if row["code"] != code or row["phase_ps"] != point["phase_ps"]:
        raise ValueError(f"{tag}: strobe code or phase differs from the selection")
    for key in (*EDGES, "min_high_ps", "min_low_ps"):
        integer(row[key], key, 0)
    if row["capture_rise_ps"] - row["launch_rise_ps"] != point["phase_ps"]:
        raise ValueError(f"{tag}: inconsistent strobe phase")
    if period // 2 < max(row["min_high_ps"], row["min_low_ps"]):
        raise ValueError(f"{tag}: source pulse too short for strobe")
    return {key: row[key] for key in EDGES}


def shifted(sdf, info, delays):
    """Preserve the extracted tree and add only the bank-specific clock delay at each leaf."""
    # Move the common delay to the source. A long interconnect delay can
    # otherwise filter a pulse before it reaches the flop.
    common = min(delays.values())
    banks = {inst: "launch" for inst in info["launches"]}
    banks.update({inst: "capture" for inst in info["captures"]})
    seen = set()

    def triplet(text, offset):
        if not re.fullmatch(r"\d+\.\d{6}(?::\d+\.\d{6}){2}", text):
            raise ValueError("expected three clock delays in ns at fs precision")
        fields = []
        for value in text.split(":"):
            fs = int(value.replace(".", "")) + offset * 1000
            fields.append(f"{fs // 1000000}.{fs % 1000000:06d}")
        return "(" + ":".join(fields) + ")"

    def leaf(match):
        inst = match[2]
        if inst not in banks or inst in seen:
            raise ValueError(f"unexpected clock wire at {inst}")
        seen.add(inst)
        bank = banks[inst]
        rise = triplet(match[3], delays[bank + "_rise_ps"] - common)
        fall = triplet(match[4], delays[bank + "_fall_ps"] - common)
        return match[1] + rise + " " + fall + ")"

    output = LEAF.sub(leaf, sdf)
    if seen != banks.keys():
        raise ValueError("missing SDF clock leaf")
    for edge in ("rise", "fall"):
        falling = edge == "fall"
        base = check.clock_insertions(sdf, banks, falling=falling)
        actual = check.clock_insertions(output, banks, falling=falling)
        for inst, bank in banks.items():
            if actual[inst] + 1000 * common != base[inst] + 1000 * delays[f"{bank}_{edge}_ps"]:
                raise ValueError(f"incorrect {edge} delay at {inst}/CLK")
    return output


def pulse_checks(raw, info, period, uncertainty, rising, falling):
    """Check the high and low widths at each routed flop, including duty distortion."""
    names = info["launches"] + info["captures"]
    limits = {}
    for section in raw.split("\n (CELL\n")[1:]:
        match = re.search(r"\(INSTANCE (\w+)\)", section)
        if not match or match[1] not in rising:
            continue
        inst = match[1]
        rows = re.findall(r"\(WIDTH \((posedge|negedge) CLK\)" + launch.TRIPLET + r"\)", section)
        if inst in limits or len(rows) != 2 or set(dict(rows)) != set(launch.EDGES):
            raise ValueError(f"incomplete clock pulse checks at {inst}")
        limits[inst] = {edge: int(value.replace(".", "")) for edge, value in rows}
    if limits.keys() != rising.keys():
        raise ValueError("missing raw clock pulse checks")
    widths = {}
    for inst in names:
        high = period * 500 + falling[inst] - rising[inst]
        low = period * 1000 - high
        slacks = [width - limits[inst][edge] - uncertainty * 1000
                  for width, edge in zip((high, low), launch.EDGES)]
        if min(slacks) < 0:
            raise ValueError(f"{inst}/CLK: pulse width violation ({min(slacks)} fs)")
        widths[inst] = dict(high_fs=high, low_fs=low, slack_fs=min(slacks))
    return widths


def pulse_widths(raw, info, sdf, period, uncertainty):
    names = info["launches"] + info["captures"]
    return pulse_checks(raw, info, period, uncertainty, check.clock_insertions(sdf, names),
                        check.clock_insertions(sdf, names, falling=True))


def bench(name, info):
    """Drive from the original capture-zero reference in the launch clock domain."""
    settings = info["programmed"]["cases"]
    source = []
    for i, (tag, row) in enumerate(settings.items()):
        source.append(("`ifdef" if i == 0 else "`elsif") + " CORNER_" + tag.upper())
        start_ps = clock_reference(row)["first_source_fs"] // 1000
        source.append(f"    localparam int StartPs = {start_ps};")
        source.append(f"    localparam longint DriveFs = {row['drive_clock_fs']};")
    source.append("`endif")
    clock = "\n".join(source) + "\n" + trial.CLOCK.replace("#50001;", "#StartPs;")
    template = trial.bench(name, info, clock=clock)
    drive = """            if (i == 1) begin
                @(posedge clk);
                #(DriveFs / 1000.0 + period_ps / 2.0);
            end else
                #(period_ps);"""
    anchor = "            @(posedge capture_clk[0]);\n            #(period_ps / 2.0);"
    if template.count(anchor) != 1:
        raise ValueError("unexpected gate drive template")
    monitors = (Path(__file__).parent / "programmed_clock.sv.in").read_text()
    return template.replace(anchor, drive).replace("endmodule", monitors + "endmodule")


def clock_reference(row):
    """Use the same origin for launch and capture IDs, including the common delay."""
    return dict(first_source_fs=check.FIRST_SOURCE_FS + 1000 * min(row["offsets"].values()),
                drive_clock_fs=row["drive_clock_fs"])


def check_clock(folder, logs, tag, period, latency, info, clocks, result):
    """Rebuild the annotated clock independently and match every observed pulse."""
    programmed = info["programmed"]
    row = programmed["cases"][tag]
    if (latency != 2 or row["period_ps"] != period
            or trial.digest(folder / "settings.json") != programmed["settings_sha256"]):
        raise ValueError(f"{tag}: stale clock selection")
    settings = check.read(folder / "settings.json")
    point = selected(settings, [tag])[tag]
    strobe = None
    if point["code"] is not None:
        if trial.digest(folder / "strobe.json") != programmed["strobe_sha256"]:
            raise ValueError("stale strobe measurements")
        strobe = check.read(folder / "strobe.json")
    delays = offsets(point, tag, strobe)
    if row["offsets"] != delays or any(row[key] != value for key, value in point.items()):
        raise ValueError(f"{tag}: inconsistent programmed delays")
    raw = (folder / tag / "raw.sdf").read_text()
    if trial.digest(folder / tag / "raw.sdf") != info["annotation"][tag]["raw_sdf_sha256"]:
        raise ValueError(f"{tag}: changed raw SDF")
    cells, _ = trial.checked_interface(folder, info)
    base, _ = trial.delays(raw, cells, info["captures"], (folder / "cells.v").read_text())
    if sha256(base.encode()).hexdigest() != settings["sha256"][f"{tag}.sdf"]:
        raise ValueError(f"{tag}: raw SDF differs from preflight")
    sdf = (folder / f"{tag}.sdf").read_text()
    if sdf != shifted(base, info, delays):
        raise ValueError(f"{tag}: SDF differs from programmed clock")
    anchor = clocks[info["captures"][0]] - 1000 * point["phase_ps"]
    if anchor != row["drive_clock_fs"]:
        raise ValueError(f"{tag}: incorrect input drive reference")
    start = clock_reference(row)["first_source_fs"]
    u = check.read(folder / "timing.json")["uncertainty_ps"]
    widths = pulse_widths(raw, info, sdf, period, u)
    verify_pulses(logs, tag, period, info, clocks, result, row, start, widths)


def verify_pulses(logs, tag, period, info, clocks, result, row, start, widths):
    """Check the absolute first clock edge and all complete pulse widths."""
    names = info["launches"] + info["captures"]
    observed = set()
    for line in (logs / f"{tag}_{period}.log").read_text().splitlines():
        if not line.startswith("CLOCK "):
            continue
        bit, first, high, low, count = map(int, line.split()[1:])
        if not 0 <= bit < len(names) or bit in observed:
            raise ValueError(f"unexpected clock monitor {bit}")
        inst = names[bit]
        if (first != start + clocks[inst] or count != info["words"] - 1
                or high != widths[inst]["high_fs"] or low != widths[inst]["low_fs"]):
            raise ValueError(f"{inst}/CLK: pulse trace differs from SDF")
        observed.add(bit)
    if len(observed) != len(widths):
        raise ValueError(f"{tag}: incomplete clock monitoring")
    result.update(setting=row, clock_pins=len(widths),
                  min_pulse_slack_fs=min(w["slack_fs"] for w in widths.values()))


def prepare(source, name, settings_path, strobe_path, corners=()):
    """Make a fresh trial without editing the preflight inputs."""
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name):
        raise ValueError("expected a single trial directory name")
    info = check.read(source / "manifest.json")
    if not info["top"].endswith("_wave") or info["middles"] or info["words"] != 10000:
        raise ValueError("expected a wave export with 10,000 words")
    settings = check.read(settings_path)
    points = selected(settings, corners)
    timing, _, directional, hashes = autotune.measure(ROOT / info["route"], source)
    if any(settings["sha256"].get(key) != value for key, value in hashes.items()):
        raise ValueError("settings differ from the routed preflight")
    strobe = None
    programmed = dict(settings_sha256=trial.digest(settings_path),
                      preflight_sha256=trial.digest(source / "manifest.json"), cases={})
    if "strobe.json" in settings["sha256"] or any(point["code"] is not None for point in points.values()):
        from strobe.check import check as check_strobe

        programmed["strobe_sha256"] = trial.digest(strobe_path)
        if settings["sha256"]["strobe.json"] != programmed["strobe_sha256"]:
            raise ValueError("strobe measurements differ from the selection")
        strobe = check.read(strobe_path)
        check_strobe(strobe)
    info["programmed"] = programmed
    info["sha256"].pop("table.json", None)
    cases, files = [], {}
    for tag, point in points.items():
        period = point["period_ps"]
        if period < directional[tag]["min_period_ps"]:
            raise ValueError(f"{tag}: period below directional pulse floor")
        delays = offsets(point, tag, strobe)
        checks, clocks, capture, u, coverage = launch.load(source, tag)
        if settings["sha256"].get(f"{tag}/raw.sdf", coverage["raw_sdf_sha256"]) != coverage["raw_sdf_sha256"]:
            raise ValueError(f"{tag}: launch timing differs from selection")
        margins = launch.margins(checks, clocks, capture, period, u, 0, 0)
        if not margins["passed"]:
            raise ValueError(f"{tag}: launch setup or hold fails")
        corner, = [c for c in timing["corners"] if c["name"].startswith(tag + "_")]
        static = solve(dict(timing, corners=[corner]), 2, point["phase_ps"], period)
        if not static["feasible"]:
            raise ValueError(f"{tag}: selected setting fails {static['worst_check']}")
        sdf = shifted((source / f"{tag}.sdf").read_text(), info, delays)
        pulse_widths((source / tag / "raw.sdf").read_text(), info, sdf, period, u)
        anchor = clocks[capture] + (delays["launch_rise_ps"] - min(delays.values())) * 1000
        programmed["cases"][tag] = dict(point, offsets=delays, drive_clock_fs=anchor,
                                        launch=margins, static_checks=static["checks"])
        cases.append([tag, period, 2])
        files[tag] = sdf
    out = ROOT / "build/gate" / name
    out.mkdir(parents=True)
    for filename in ("cells.v", "routed.v", "timing.json", "directional.json"):
        shutil.copyfile(source / filename, out / filename)
    if "custom" in info:
        shutil.copyfile(source / "vectors.hex", out / "vectors.hex")
    shutil.copyfile(settings_path, out / "settings.json")
    if strobe is not None:
        shutil.copyfile(strobe_path, out / "strobe.json")
    for tag, sdf in files.items():
        (out / tag).mkdir()
        shutil.copyfile(source / tag / "raw.sdf", out / tag / "raw.sdf")
        path = out / f"{tag}.sdf"
        path.write_text(sdf)
        info["annotation"][tag]["sdf_sha256"] = trial.digest(path)
    (out / "gate_tb.sv").write_text(bench(name, info))
    info["sha256"]["gate_tb.sv"] = trial.digest(out / "gate_tb.sv")
    trial.dump(out / "manifest.json", info)
    trial.dump(out / "cases.json", cases)
    return out


def run(out, model="programmed"):
    """Retain the launcher's status even if simulation stops before all corners run."""
    result = dict(passed=False, logs=None, exit_code=None, cases={},
                  settings=check.read(out / "manifest.json")[model])
    with subprocess.Popen([LAB / "scripts/cae.sh", "wave-gate", out.name],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        for line in proc.stdout:
            print(line, end="", flush=True)
            if line.startswith("Local results in "):
                result["logs"] = line.removeprefix("Local results in ").strip()
    status = proc.returncode
    try:
        if result["logs"]:
            logs = Path(result["logs"])
            if (logs / "pin_checks.json").exists():
                result["cases"] = check.read(logs / "pin_checks.json")
            for name in ("settings.json", "strobe.json", "integrated.json"):
                if (out / name).exists():
                    shutil.copyfile(out / name, logs / name)
        expected = {f"{tag}_{period}" for tag, period, _ in check.read(out / "cases.json")}
        result["passed"] = (status == 0 and result["cases"].keys() == expected
                            and all(case["passed"] for case in result["cases"].values()))
    except (OSError, ValueError, KeyError, TypeError) as error:
        result["error"] = str(error)
    result["exit_code"] = status or int(not result["passed"])
    trial.dump(out / "result.json", result)
    print(out / "result.json")
    return result["exit_code"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preflight", type=Path)
    parser.add_argument("name", help="fresh trial name under build/gate")
    parser.add_argument("settings", type=Path)
    parser.add_argument("--strobe", type=Path, default=ROOT / "strobe/results.json")
    parser.add_argument("--corner", choices=autotune.CORNERS, action="append")
    parser.add_argument("--run", action="store_true", help="launch the CAE VCS regression")
    args = parser.parse_args()
    try:
        out = prepare(args.preflight, args.name, args.settings, args.strobe, args.corner)
        print(out, flush=True)
        return run(out) if args.run else 0
    except (OSError, KeyError, TypeError, ValueError, IndexError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
