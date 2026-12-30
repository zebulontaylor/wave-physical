"""Stage two phase-interleaved copies of a routed INT8 array for wave-int8-gate.

From wave-physical, run python3 -B -m int8.pair build/gate/SINGLE PAIR.
Both instances use the original cell models, SDF and vector file.
"""
import argparse
import json
from pathlib import Path
import re
import shutil

from int8 import power


WRAPPER = power.ROOT.parent / "wave-array/rtl/int8/int8_pair.sv"
PULSE_PORTS = ("fast0", "eval0", "fast1", "eval1")


def pulse_roots(bench, variant, period):
    """Recover the exported primary-port phases and widths, including wraparound."""
    roots = {}
    for port in PULSE_PORTS:
        matches = re.findall(
            rf"#\(period_ps \+ (\d+)\);\s*forever begin\s*{port} = '1;\s*#(\d+);"
            rf"\s*{port} = '0;\s*#\(period_ps - \2\);", bench)
        if variant == "pipe" and not matches:
            continue
        if len(matches) != 1 or variant != "surf":
            raise ValueError(f"expected one {port} schedule for surf only")
        start, width = map(int, matches[0])
        if not 0 <= start < period or not 0 < width < period:
            raise ValueError(f"invalid {port} phase or width")
        roots[port] = start, width
    return roots


def bench(name, period, latency, bits, roots):
    drives = []
    for port, (start, width) in roots.items():
        drives.append(f"""        initial begin
            #(period_ps + lane * period_ps / 2.0 + {start});
            forever begin
                {port}[lane] = '1;
                #{width};
                {port}[lane] = '0;
                #(period_ps - {width});
            end
        end""")
    values = dict(TRIAL=name, PERIOD=period, LATENCY=latency, SUM_BITS=4 * bits,
                  LENGTH=power.LENGTH, MATRICES=power.MATRICES,
                  PULSE_DECLS="\n".join(f"    logic [1:0][3:0] {p} = 0;" for p in roots),
                  PULSE_DRIVES="\n".join(drives), PORTS="".join(f", .{p}" for p in roots))
    template = Path(__file__).with_name("pair_tb.sv.in").read_text()
    return re.sub(r"@(\w+)@", lambda m: str(values[m[1]]), template)


def read_trial(folder):
    info = json.loads((folder / "manifest.json").read_text())
    period, latency = info["period_ps"], info["latency"]
    bits = info.get("acc_bits", 32)
    if (info["variant"] not in ("pipe", "surf") or bits not in (24, 32) or
            type(period) is not int or period <= 0 or type(latency) is not int or latency <= 0):
        raise ValueError("invalid INT8 gate trial")
    if info["sha256"] != {k: power.digest(folder / k) for k in power.FILES}:
        raise ValueError("gate inputs differ from manifest")
    words = (folder / "vectors.hex").read_text().splitlines()
    if len(words) != power.MATRICES * power.LENGTH or any(
            not re.fullmatch(rf"[0-9a-fA-F]{{{bits + 8}}}", word) for word in words):
        raise ValueError("incorrect vector count or width")
    return info, words


def prepare(single, name, gate_root=power.ROOT / "build/gate"):
    if not re.fullmatch(r"[\w][\w.-]*", name):
        raise ValueError("invalid gate trial name")
    source, _ = read_trial(single)
    period, latency = source["period_ps"], source["latency"]
    bits = source.get("acc_bits", 32)
    hashes = source["sha256"]
    if source.get("lanes", 1) != 1 or hashes["routed.v"] != source["source_sha256"]["routed.v"]:
        raise ValueError("expected a single routed INT8 array trial")
    original = (single / "power_tb.sv").read_text()
    for label, value in (("period_ps", period), ("Latency", latency), ("Length", power.LENGTH),
                         ("Matrices", power.MATRICES), ("ResetCycles", 8)):
        if not re.search(rf"\b{label} = {value}\b", original):
            raise ValueError(f"single-lane bench disagrees with manifest or workload for {label}")
    roots = pulse_roots(original, source["variant"], period)
    wrapper = WRAPPER.read_text()
    if roots:
        wrapper = "`define INT8_SURF\n" + wrapper
    if bits == 24:
        wrapper = "`define INT8_ACC24\n" + wrapper
    out = gate_root / name
    out.mkdir(parents=True)
    for file in ("cells.v", "vectors.hex", "power.sdf"):
        shutil.copyfile(single / file, out / file)
    (out / "routed.v").write_bytes((single / "routed.v").read_bytes() + b"\n" + wrapper.encode())
    (out / "power_tb.sv").write_text(bench(name, period, latency, bits, roots))
    info = dict(source, lanes=2, acc_bits=bits, launch_interval_fs=period * 500,
                lane_matrix_offsets=[0, 1], source_trial=single.name,
                single_sha256=hashes, wrapper_sha256=power.digest(WRAPPER),
                sha256={k: power.digest(out / k) for k in power.FILES})
    power.dump(out / "manifest.json", info)
    return out


def check_results(logs):
    """Verify all interleaved launches, read times and results from the saved gate files."""
    info, words = read_trial(logs)
    period, latency = info["period_ps"], info["latency"]
    step_fs = period * 500
    if (info["lanes"] != 2 or info["lane_matrix_offsets"] != [0, 1] or
            info["launch_interval_fs"] != step_fs):
        raise ValueError("invalid interleaved gate manifest")
    timing = ["launch lane launch_fs sample_fs"]
    for slot in range(2 * len(words)):
        # Eight reset edges precede the first launch at 9 periods.
        launch = (18 + slot) * step_fs
        timing.append(f"{slot} {slot % 2} {launch} {launch + 900 * period}")
    if (logs / "power.log").read_text().splitlines() != timing:
        raise ValueError("incorrect pair launch or read timing")
    results = []
    for i in range(power.LENGTH - 1, len(words), power.LENGTH):
        for lane in range(2):
            index = (i + lane * power.LENGTH) % len(words)
            results.append(f"{2 * (i + latency) + lane} {words[index][:-8].lower()}")
    if (logs / "results.log").read_text().lower().splitlines() != results:
        raise ValueError("incorrect pair result data or order")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("single", type=Path, help="single-lane gate trial directory")
    parser.add_argument("name", help="new gate trial name")
    args = parser.parse_args()
    prepare(args.single, args.name)
    print(f"../wave-lab/scripts/cae.sh wave-int8-gate {args.name}")


if __name__ == "__main__":
    main()
