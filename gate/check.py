#!/usr/bin/env python3
"""Check gate traces against the driven words and each receiver's routed margins."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "wave-lab/scripts"))
from compare import read, validate
from verify_trace import inspect
from vcs import gate_cases

# Launch, midpoint and capture flops in each unrolled datapath.
WIDTHS = {"parity_wave": (64, 0, 1),
          "small_hd_wave": (24, 0, 8), "small_hd_pipe": (24, 12, 8),
          "dot4_wave": (32, 0, 10), "dot4csa_wave": (32, 0, 10),
          "dot4csa_pipe": (32, 4, 10),
          "dot4csa_low3_pipe": (32, 3, 10),
          **{f"dot4csa_{variant}_wave": (32, 0, 10)
             for variant in ("group", "sym", "group_sym", "mux", "group_mux")},
          "dot4compact_wave": (32, 0, 10),
          "dot4_pipe": (32, 32, 10), "dot4cut_pipe": (32, 22, 10),
          "tiled_wave": (64, 0, 40), "tiledcsa_wave": (64, 0, 40),
          "tiledcompact_wave": (64, 0, 40), "tiledcompact_pipe": (64, 60, 40)}
FIRST_SOURCE_FS = 50_001_000


def clock_paths(sdf, *, falling=False):
    """Read interconnect and clock buffer arcs for one output polarity."""
    if "(TIMESCALE 1ns)" not in sdf:
        raise ValueError("expected the OpenSTA 1 ns SDF timescale")
    # The last field of each OpenSTA triplet is the MAXIMUM delay in ns.
    delay = r" \([0-9.]+:[0-9.]+:(\d+\.\d{6})\)"
    if falling:
        delay = r" \([0-9.]+:[0-9.]+:\d+\.\d{6}\)" + delay
    paths = {}

    def add(src, dest, delay):
        if dest in paths:
            raise ValueError(f"multiple drivers at {dest}")
        paths[dest] = src, int(delay.replace(".", ""))

    for src, dest, value in re.findall(r"\(INTERCONNECT (\S+) (\S+)" + delay, sdf):
        add(src, dest, value)
    for cell, value in re.findall(r'\(CELLTYPE "sky130_fd_sc_hd__clkbuf_\d+"\)\s+'
                                  r"\(INSTANCE (\w+)\)\s+\(DELAY\s+\(ABSOLUTE\s+"
                                  r"\(IOPATH A X" + delay, sdf):
        add(cell + "/A", cell + "/X", value)
    return paths


def clock_insertions(sdf, captures, *, falling=False):
    """Follow one edge through the single-root, non-inverting buffer tree."""
    paths = clock_paths(sdf, falling=falling)
    result = {}
    for inst in captures:
        dest, total, seen = inst + "/CLK", 0, set()
        while dest != "clk":
            if dest in seen or dest not in paths:
                raise ValueError(f"loop or missing clock arc at {dest}")
            seen.add(dest)
            dest, delay = paths[dest]
            total += delay
        result[inst] = total
    return result


def load_clocks(trial, logs, tag, manifest):
    name = tag + ".sdf"
    path = trial / name
    if trial == logs and not path.is_file():
        # The CAE log directory has a copy of the manifest, not the SDF.
        staged = (logs / "inputs.sha256").read_text().splitlines()
        source, = [line.split()[1] for line in staged if line.endswith("/" + name)]
        if not re.fullmatch(r"build/gate/[\w][\w.-]*/\w+\.sdf", source):
            raise ValueError(f"invalid staged SDF path {source}")
        path = Path(__file__).resolve().parents[1] / source
    sdf = path.read_bytes()
    if sha256(sdf).hexdigest() != manifest["annotation"][tag]["sdf_sha256"]:
        raise ValueError(f"{name} does not match the trial manifest")
    pins = manifest["captures"]
    if manifest.get("check_launch_clocks"):
        pins = pins + manifest["launches"]
    if "integrated" in manifest:
        from gate import integrated
        code = manifest["integrated"]["cases"][tag]["code"]
        return integrated.clock_insertions(sdf.decode(), pins, code)[0]
    return clock_insertions(sdf.decode(), pins)


def dot4(a, b):
    return sum(((a >> i) & 15) * ((b >> i) & 15) for i in range(0, 16, 4))


def reference(top, packed):
    if not 0 <= packed < 1 << WIDTHS[top][0]:
        raise ValueError(f"input out of range for {top}")
    if top == "parity_wave":
        return packed.bit_count() & 1
    if top in ("small_hd_wave", "small_hd_pipe"):
        diff = (packed & 0xfff) ^ (packed >> 12)
        return sum(((diff >> (3*i)) & 7).bit_count() << (2*i) for i in range(4))
    if top in ("tiled_wave", "tiledcsa_wave", "tiledcompact_wave", "tiledcompact_pipe"):
        rows, cols = packed & 0xffffffff, packed >> 32
        return sum(dot4(rows >> (16*r), cols >> (16*c)) << (10*(2*r + c))
                   for r in range(2) for c in range(2))
    return dot4(packed, packed >> 16)


def stimulus(path, top, words, period_fs, vectors=None):
    drives, expected = [], []
    with path.open() as stream:
        for i, line in enumerate(stream):
            row = line.split()
            if (len(row) != 5 or row[0] != "W" or not row[1].isdecimal() or row[2] != str(i)
                    or not all(re.fullmatch("[0-9A-Fa-f]+", token) for token in row[3:])):
                raise ValueError(f"launch {i}: malformed stimulus or wrong launch ID")
            t = int(row[1])
            if (i == 0 and t != 1000) or (i >= 2 and t != drives[-1] + period_fs):
                raise ValueError(f"launch {i}: unexpected drive time {t} fs")
            if vectors is not None:
                if i >= len(vectors) or int(row[3], 16) != vectors[i][0]:
                    raise ValueError(f"launch {i}: input {row[3]} differs from vectors.hex")
                value = vectors[i][1]
            else:
                try:
                    value = reference(top, int(row[3], 16))
                except ValueError as error:
                    raise ValueError(f"launch {i}: {error}") from error
            if value != int(row[4], 16):
                raise ValueError(f"launch {i}: input {row[3]} expected {value:x}, W gives {row[4]}")
            drives.append(t)
            expected.append(value)
    if len(drives) != words:
        raise ValueError(f"expected {words} launches, got {len(drives)}")
    return drives, expected


def check_pin(path, bit, drives, expected, period, latency, margins, clock_fs,
              first_source_fs=FIRST_SOURCE_FS, drive_clock_fs=None):
    lines = path.read_text().splitlines()
    # Validate the bench's C predictions independently before using them to judge D.
    launch = 0
    for line in lines:
        row = line.split()
        if row and row[0] == "C":
            if len(row) != 4 or row[2] != str(launch) or launch >= len(expected):
                raise ValueError(f"launch {launch}: malformed or misplaced capture {line!r}")
            value = (expected[launch] >> bit) & 1
            if row[3] != str(value):
                raise ValueError(f"launch {launch} at {row[1]} fs: expected {value}, C gives {row[3]}")
            launch += 1
    result = inspect(lines, margins, period, len(expected))
    period_fs = period * 1000
    first_edge = result["first_capture_fs"] - latency * period_fs
    insertion = first_edge - first_source_fs
    if insertion != clock_fs:
        raise ValueError(f"launch 0: clock insertion {insertion} fs differs from SDF {clock_fs} fs")
    # Most benches drive from capture zero. With delayed capture clocks the
    # source may instead follow the first launch leaf.
    anchor = first_edge if drive_clock_fs is None else first_source_fs + drive_clock_fs
    if bit == 0 and len(drives) > 1 and drives[1] != anchor + period_fs // 2:
        raise ValueError("launch 0: first capture is misaligned with the stimulus clock")
    if int(lines[-1].split()[1]) != result["last_capture_fs"] + 900 * period:
        raise ValueError("expected E at 0.9 periods after the last capture")
    return dict(**result, insertion_fs=insertion)


def check_launches(lines, instances, words, period_fs, clocks, first_source_fs):
    """Every launch monitor must see the entire stream, including constant input bits."""
    seen = set()
    for line in lines:
        if not line.startswith("LAUNCH "):
            continue
        bit, first, last, count = map(int, line.split()[1:])
        if bit in seen or not 0 <= bit < len(instances):
            raise ValueError(f"unexpected launch monitor {bit}")
        seen.add(bit)
        pin = instances[bit]
        if first != first_source_fs + clocks[pin]:
            raise ValueError(f"launch 0: input {pin}/CLK at {first} fs differs from SDF")
        if count != words or last != first + (words - 1) * period_fs:
            raise ValueError(f"incomplete stream at {pin}/CLK")
    if len(seen) != len(instances):
        raise ValueError(f"expected {len(instances)} launch monitors, got {len(seen)}")


def check_case(logs, case, period, latency, manifest, rows, uncertainty, clocks, result,
               first_source_fs=FIRST_SOURCE_FS, vectors=None, drive_clock_fs=None):
    pins = result["pins"]
    # A fatal launch or Q check stops simulation before the last W and E records.
    simulation = logs / f"{case}.log"
    if simulation.exists():
        lines = simulation.read_text().splitlines()
        for line in lines:
            failure = re.search(r"Launch (\d+) (input|output) (\d+) [DQ]=", line)
            if failure:
                index, port, bit = failure.groups()
                flops = manifest["launches" if port == "input" else "captures"]
                record_error(result, f"launch {index}: {line.strip()}", flops[int(bit)])
                break
        else:
            if manifest.get("check_launch_clocks"):
                check_launches(lines, manifest["launches"], manifest["words"], 1000 * period,
                               clocks, first_source_fs)
    elif manifest.get("check_launch_clocks") or vectors is not None:
        raise ValueError(f"missing launch log {simulation.name}")
    drives, expected = stimulus(logs / f"{case}_stimulus.log", manifest["top"],
                               manifest["words"], period * 1000, vectors)
    if vectors is not None:
        # Edges 2 through Words-1 compare adjacent expected words for either latency.
        count = sum(a != b for a, b in zip(expected, expected[1:-1]))
        marker = (f"PASS gate_tb period_ps={period} expect_cycles={latency} "
                  f"checked={len(expected)} other_epoch_mismatches={count}")
        if count == 0 or [line for line in lines if line.startswith("PASS gate_tb ")] != [marker]:
            raise ValueError(f"expected {count} disagreements with the other launch index")
        result["other_epoch_mismatches"] = count
    for bit, instance in enumerate(manifest["captures"]):
        pin = instance + "/D"
        margins = {}
        for level, edge in (("0", "fall"), ("1", "rise")):
            row = rows[f"{pin}:{edge}"]
            margins[level] = [1000 * max(0, row[k] + uncertainty) for k in ("setup_ps", "hold_ps")]
        try:
            path = logs / f"{case}_bit{bit}_events.log"
            pins[pin] = check_pin(path, bit, drives, expected, period, latency, margins,
                                  clocks[instance], first_source_fs, drive_clock_fs)
        except (OSError, ValueError) as error:
            pins[pin] = dict(error=str(error), margins_fs=margins)
            record_error(result, str(error), pin)
        pins[pin]["bit"] = bit


def record_error(result, message, pin=None):
    result["passed"] = False
    result.setdefault("errors", []).append(f"{pin}: {message}" if pin else message)
    # The shared trace checker identifies the failing launch in timing and D errors.
    match = re.match(r"launch (\d+)\b", message)
    if match:
        launch = int(match[1])
        if result["first_bad_launch"] is None or launch < result["first_bad_launch"]["index"]:
            result["first_bad_launch"] = dict(index=launch, pin=pin, reason=message)


def check_annotation(logs, tag, coverage, count):
    if (coverage["flops"] != count or coverage["cell_arcs"] < count or coverage["wires"] <= 0
            or not 0 <= coverage["conditional_arcs"] <= coverage["cell_arcs"]
            or not re.fullmatch("[0-9a-f]{64}", coverage["sdf_sha256"])):
        raise ValueError(f"invalid {tag} annotation counts or SDF hash")
    path = logs / f"compile_{tag}.log"
    log = path.read_text()
    for kind in ("errors", "warnings"):
        if re.findall(rf"Total {kind}:\s*(\d+)", log) != ["0"]:
            raise ValueError(f"missing or nonzero SDF {kind} in {path.name}")
    if re.search(r"Warning-\[SDF|Error-\[", log, re.I):
        raise ValueError(f"check SDF diagnostics in {path.name}")


def check_hashes(logs, manifest, hashes, cases):
    # CAE records the staged inputs. A trial name alone cannot identify a rerun.
    if not (logs / "inputs.sha256").exists():
        return
    staged = {}
    for path in (logs / "inputs.sha256", logs / "checks.sha256"):
        if path.exists():
            for line in path.read_text().splitlines():
                digest, source = line.split()
                name = Path(source).name
                if name in staged:
                    raise ValueError(f"duplicate staged input {name}")
                staged[name] = digest
    expected = {name: manifest["sha256"][name] for name in ("cells.v", "routed.v", "gate_tb.sv")}
    if "custom" in manifest:
        expected["vectors.hex"] = manifest["sha256"]["vectors.hex"]
    expected["cases.json"] = hashes["cases.json"]
    if (logs / "checks.sha256").exists():
        expected.update(hashes)
    if "table.json" in manifest["sha256"]:
        for name in ("table.json", "directional.json"):
            expected[name] = manifest["sha256"][name]
            if sha256((logs / name).read_bytes()).hexdigest() != expected[name]:
                raise ValueError(f"stale calibration snapshot {name}")
        table = read(logs / "table.json")
        presets = sorted([entry["tag"], entry["period_ps"], 2] for entry in table["entries"])
        if table["feasible"] is not True or sorted(cases) != presets:
            raise ValueError("simulated periods differ from selected clock presets")
    for tag, _, _ in cases:
        expected[f"{tag}.sdf"] = manifest["annotation"][tag]["sdf_sha256"]
    for name, digest in expected.items():
        if staged.get(name) != digest:
            raise ValueError(f"{name} does not match the staged inputs")
    if hashes["timing.json"] != manifest["sha256"]["timing.json"]:
        raise ValueError("timing.json does not match the trial manifest")


def banks(folder, manifest):
    """Check custom bank order and load answers before opening any simulator logs."""
    if "integrated" in manifest:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from gate import integrated
        return integrated.banks(folder, manifest)
    if "custom" not in manifest:
        if manifest["top"] == "dot4csa_wave" and manifest.get("storage") in ("latch", "fall"):
            return (32, 10, 10), None
        return WIDTHS[manifest["top"]], None
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from gate import trial

    trial.checked_interface(folder, manifest)
    n, m = trial.custom.widths(manifest["custom"])
    return (n, 0, m), trial.custom.saved(folder, manifest)


def check(trial, logs):
    manifest = read(trial / "manifest.json")
    data = read(trial / "timing.json")
    validate(data)
    top = manifest["top"]
    widths, vectors = banks(trial, manifest)
    launches, middles, captures = manifest["launches"], manifest.get("middles", []), manifest["captures"]
    if ((len(launches), len(middles), len(captures)) != widths
            or len(set(launches + middles + captures)) != sum(widths)
            or type(manifest["words"]) is not int or manifest["words"] < 1):
        raise ValueError(f"invalid register counts, instances or word count for {top}")
    endpoints = {f"{inst}/D:{edge}" for inst in middles + captures for edge in ("rise", "fall")}
    cases = gate_cases(trial / "cases.json")
    hashes = {name: sha256((trial / name).read_bytes()).hexdigest()
              for name in ("manifest.json", "cases.json", "timing.json")}
    if vectors is not None:
        hashes["vectors.hex"] = manifest["sha256"]["vectors.hex"]
    check_hashes(logs, manifest, hashes, cases)
    reports = {}
    for tag, period, latency in cases:
        case = f"{tag}_{period}"
        result = dict(top=top, expected_latency=latency, seed=manifest["seed"], words=manifest["words"],
                      sha256=hashes, passed=True, first_bad_launch=None, pins={})
        reports[case] = result
        try:
            result["annotation"] = manifest["annotation"][tag]
            check_annotation(logs, tag, result["annotation"], sum(widths))
            corner, = [c for c in data["corners"] if c["name"].startswith(tag + "_")]
            rows = {r["name"]: r for r in corner["endpoints"]}
            if rows.keys() != endpoints:
                raise ValueError("timing endpoints do not match the midpoint and capture banks")
            clocks = load_clocks(trial, logs, tag, manifest)
            options = {}
            if "programmed" in manifest:
                sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                from gate import programmable
                options = programmable.clock_reference(manifest["programmed"]["cases"][tag])
            if "integrated" in manifest:
                from gate import integrated
                anchor = manifest["integrated"]["cases"][tag]["drive_reference"]
                options = dict(drive_clock_fs=clocks[anchor])
            check_case(logs, case, period, latency, manifest, rows, data["uncertainty_ps"], clocks, result,
                       vectors=vectors, **options)
            if "programmed" in manifest and result["passed"]:
                programmable.check_clock(trial, logs, tag, period, latency, manifest, clocks, result)
            if "integrated" in manifest and result["passed"]:
                integrated.check_clock(trial, logs, tag, period, latency, manifest, clocks, result)
        except (OSError, IndexError, KeyError, TypeError, ValueError) as error:
            record_error(result, str(error))
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    try:
        reports = check(args.trial, args.logs)
    except (OSError, KeyError, TypeError, ValueError) as error:
        reports = {"trial": dict(passed=False, errors=[str(error)])}
    (args.logs / "pin_checks.json").write_text(json.dumps(reports, indent=2) + "\n")
    for case, result in reports.items():
        if result["passed"]:
            print(f"PASS {case} {len(result['pins'])} pins × {result['words']} captures")
        else:
            print(f"FAIL {case} {result.get('first_bad_launch') or result['errors'][0]}")
    return int(any(not r["passed"] for r in reports.values()))


if __name__ == "__main__":
    sys.exit(main())
