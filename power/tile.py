#!/usr/bin/env python3
"""Measure a routed 2×2 tile case or replay the guarded energy comparison."""

import argparse
from functools import lru_cache
from hashlib import sha256
import math
import os
from pathlib import Path

from estimate import BASELINE, CORNERS, HERE, ROOT, digest, dump, estimate, read
from recount import verify_reports
from gate import launch
from gate.check import reference
from replay.cases import _words
from variation import bounds

VALIDATION = ROOT.parent / "wave-lab/reports/calibration/robust/validation/tile_r3"
BOUNDS = {
    "wave": VALIDATION / "bounds.json",
    "pipe": ROOT.parent / "wave-eda/variation/results/compact_cut15_bounds.json",
}
MANIFESTS = {"pipe": ROOT.parent / "wave-lab/reports/calibration/compact_cut15/manifest.json",
             "wave": VALIDATION / "manifest.json"}
SPEF = HERE / "results/tile/spef.json"
PPM = 50_000
SEED = "0xd1b54a32d192ed03"
CLOCK = dict(jitter_ps=5, drift_ppm=1000, skew_ps=20)


@lru_cache
def golden():
    top = "tiledcompact_wave"
    stream = _words(top, 64, 10000, int(SEED, 16))
    vectors = [(v, reference(top, v)) for v in stream]
    q = "".join(f"{i} {value:010x}\n" for i, (_, value) in enumerate(vectors))
    changes = sum((vectors[i][1] ^ vectors[i - 1][1]).bit_count() for i in range(1, 9997))
    return sha256(str(vectors).encode()).hexdigest(), sha256(q.encode()).hexdigest(), changes


def spef_digest(path):
    """OpenRCX stamps fresh extractions even with identical parasitic values."""
    lines = path.read_bytes().splitlines(keepends=True)
    if not lines[2].startswith(b"*DATE "):
        raise ValueError("expected an OpenRCX SPEF header")
    del lines[2]
    return sha256(b"".join(lines)).hexdigest()


def guarded(variant, tag, period, hashes):
    data = read(BOUNDS[variant])
    rows = data["corners"][tag]["rows"]
    expected = dict(data["sha256"])
    if hashes.get("spef_without_date") == read(SPEF)[variant]:
        del expected["routed.spef"]
    if (data["clock"] != CLOCK or data["uncertainty_ps"] != 20
            or data["cycles"] != (1 if variant == "pipe" else 2) or
            any(hashes.get(k) != v for k, v in expected.items() if not k.endswith(".sdf"))):
        raise ValueError(f"{variant}: unexpected timing model or layout")
    time = bounds.available(period, data["cycles"], **CLOCK)
    checks = bounds.margins(rows, time, PPM, PPM)
    if (period not in bounds.GRID or period < data["corners"][tag]["clock_floor_ps"]
            or not all(c["passed"] for c in checks.values())):
        raise ValueError(f"{variant} {tag} {period} ps violates a guarded timing bound")
    return {k: v["slack_fs"] for k, v in checks.items()}


def input_margins(logs, tag, period):
    staged = (logs / "inputs.sha256").read_text().splitlines()
    bench, = [ROOT / line.split()[1] for line in staged if line.endswith("/gate_tb.sv")]
    if digest(bench.parent / "manifest.json") != digest(logs / "manifest.json"):
        raise ValueError("staged manifest differs from the raw SDF export")
    checks, clocks, pin, uncertainty, annotation = launch.load(bench.parent, tag)
    row = launch.margins(checks, clocks, pin, period, uncertainty, CLOCK["jitter_ps"], CLOCK["drift_ppm"])
    wire = max(value for check in checks.values() for (kind, _), value in check.items() if kind == "wire")
    extra = CLOCK["skew_ps"] * 1000 + (wire * PPM + 999999) // 1000000
    result = {kind: v[kind + "_slack_fs"] - extra for kind, v in row["worst"].items()}
    if row["checked_edges"] != 128 or min(result.values()) <= 0:
        raise ValueError("guarded input timing failed")
    return result, annotation


def verify_point(folder, point):
    traffic = point["traffic"]
    variant, tag, period = point["variant"], traffic["corner"][:2], traffic["period_ps"]
    words, q_hash, changes = golden()
    if (traffic != dict(corner=CORNERS[tag], period_ps=period, latency=2, checked=10000,
                        results=9996, seed=SEED, vcs=BASELINE, uncertainty_ps=20, words_sha256=words)
            or point["sha256"]["power_q.log"] != q_hash or point["result_q_transitions"] != changes
            or point["top"] != "tiledcompact_" + variant):
        raise ValueError(f"{folder}: mismatched stimulus or output sequence")
    if (point["guarded_fs"] != guarded(variant, tag, period, point["sha256"]) or
            min(point["guarded_launch_fs"].values()) <= 0):
        raise ValueError("incorrect timing margins")
    measured = verify_reports(folder, traffic, point)
    manifest = read(MANIFESTS[variant])
    receivers = manifest["captures"]
    if (sum(measured[pin + "/Q"][0] for pin in receivers) != changes or
            sum(measured[pin + "/D"][0] for pin in receivers) != point["receiver_d_transitions"]):
        raise ValueError("receiver transitions differ from the pin activity")
    clocks = [name for name in measured if name.endswith("/CLK")]
    count = 104 if variant == "wave" else 164
    if (len(clocks) != count or any(measured[name][0] != 19992 for name in clocks)
            or point["annotation"] != manifest["annotation"][tag]):
        raise ValueError("incomplete clock or SDF coverage")
    # Named groups are subsets of the reported total, including output loading.
    rows = (folder / "instances.rpt").read_text().splitlines()[3:]
    watts = {r[-1]: float(r[3]) for r in (row.split() for row in rows)}
    groups = {}
    for prefix, expected in (("mid_", 60 if variant == "pipe" else 0),
                             ("wp_launch_delay_", 3 if variant == "wave" else 0),
                             ("wp_delay_", 208 if variant == "wave" else 0)):
        power = [v for k, v in watts.items() if k.startswith(prefix)]
        if len(power) != expected:
            raise ValueError(f"wrong number of {prefix} cells")
        groups[prefix + "pj"] = period * math.fsum(power)
    return groups


def measure(logs, destination, libdir):
    manifest = read(logs / "manifest.json")
    (tag, period, _), = read(logs / "cases.json")
    variant = manifest["top"].rsplit("_", 1)[1]
    if manifest["top"] not in ("tiledcompact_pipe", "tiledcompact_wave"):
        raise ValueError("expected compact_cut15 or tile_r3")
    out = destination / f"{variant}_{tag}_{period}"
    normalized = spef_digest(ROOT / manifest["route"] / "routed.spef")
    hashes = dict(manifest["source_sha256"], spef_without_date=normalized)
    timing = guarded(variant, tag, period, hashes)
    inputs, annotation = input_margins(logs, tag, period)
    traffic, summary = estimate(logs, out, libdir, variant)
    summary["sha256"]["spef_without_date"] = normalized
    point = dict(summary, variant=variant, traffic=traffic, guarded_fs=timing,
                 guarded_launch_fs=inputs, annotation=annotation)
    point["groups"] = verify_point(out, point)
    dump(out / "point.json", point)
    print(f"{out.name} {point['pj_per_result']:.5f} pJ/tile", flush=True)


def compare(folder):
    rows = {}
    for tag in CORNERS:
        grid = read(VALIDATION / "validation.json")["corners"][tag]["legal_ps"]
        pipe = read(BOUNDS["pipe"])["corners"][tag]["fastest_ps_by_ppm"][str(PPM)]
        rows[tag] = {}
        trials = [("pipe", pipe), ("wave", grid[0])]
        if pipe in grid:
            trials.append(("wave", pipe))
        for variant, period in trials:
            path = folder / f"{variant}_{tag}_{period}"
            point = read(path / "point.json")
            groups = verify_point(path, point)
            if (point["variant"] != variant or point["traffic"]["corner"] != CORNERS[tag]
                    or point["traffic"]["period_ps"] != period or point["groups"].keys() != groups.keys()
                    or any(not math.isclose(point["groups"][k], value, rel_tol=1e-10)
                           for k, value in groups.items())):
                raise ValueError(f"wrong point in {path}")
            label = "matched_wave" if variant == "wave" and period == pipe else variant
            rows[tag][label] = dict(period_ps=period, million_tiles_per_second=1e6 / period,
                                    pj_per_tile=point["pj_per_result"], **point["groups"],
                                    **{k: point[k] for k in ("internal_w", "switching_w", "leakage_w",
                                                             "clock_w", "sequential_w", "combinational_w")})
        for mode, key in (("matched", "matched_wave"), ("fastest", "wave")):
            if key in rows[tag]:
                rows[tag][mode + "_change_pct"] = 100 * (
                    rows[tag][key]["pj_per_tile"] / rows[tag]["pipe"]["pj_per_tile"] - 1)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measure", type=Path, nargs="+", help="CAE log directories to analyze")
    parser.add_argument("--folder", type=Path, help="save measurements or replay from this directory")
    parser.add_argument("--summarize", action="store_true", help="write summary.json in the build directory")
    args = parser.parse_args()
    try:
        if args.measure or args.summarize:
            out = args.folder or ROOT / "build/power/tile"
            for logs in args.measure or ():
                measure(logs, out, Path(os.environ["SKY130HD"]).resolve())
            if args.summarize:
                dump(out / "summary.json", compare(out))
                print(out / "summary.json")
        else:
            out = args.folder or HERE / "results/tile"
            rows = compare(out)
            if rows != read(out / "summary.json"):
                raise ValueError("tile summary differs from the measurements")
            for tag, points in rows.items():
                for label in ("pipe", "wave", "matched_wave"):
                    if label in points:
                        p = points[label]
                        print(f"{tag} {label} {p['period_ps']} ps {p['pj_per_tile']:.5f} pJ/tile")
    except (ValueError, KeyError, OSError, IndexError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
