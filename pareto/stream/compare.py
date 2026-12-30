"""Price continuous streams and finite batches against routed arithmetic."""

import argparse
from collections import Counter
from fractions import Fraction
from hashlib import sha256
import heapq
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PHYS = HERE.parents[1]
EDA = PHYS.parent / "wave-eda"
LAB = PHYS.parent / "wave-lab"
sys.path.extend([str(PHYS), str(EDA)])
from variation.pareto import sweep
from surfing.matched_power import deep_verify, energy
from surfing.readout import registered


def read(path):
    return json.loads(path.read_bytes())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def lane(name, area, period, depth):
    require(type(period) is int and type(depth) is int and period > 0 and depth > 0
            and area > 0 and math.isfinite(area), "invalid lane")
    return dict(name=name, area_um2=area, period_ps=period, depth=depth,
                area_period=area * period, capture_ps=depth * period,
                million_results_s=1e6 / period)


def leaders(points):
    return dict(rate=min(points, key=lambda p: (p["period_ps"], p["area_um2"])),
                density=min(points, key=lambda p: p["area_period"]))


def gate_ok(case, widths, floor):
    """Only count actual VCS settings that also meet the guarded static floor."""
    n = case["words"]
    return (case["passed"] is True and case["first_bad_launch"] is None
            and case["matched_words"] == n and n >= 10000
            and floor is not None and case["period_ps"] >= floor
            and case["expected_latency"] == len(widths) - 1
            and case["input_timing"]["passed"] is True
            and len(case["pins"]) == widths[-1]
            and all(p["captures"] == n for p in case["pins"].values())
            and [(s["stage"], s["flops"], s["captures"]) for s in case["midpoints"]]
            == [(i, w, w*n) for i, w in enumerate(widths[1:-1], 1)]
            and all(s[check]["slack_fs"] >= 0 for s in case["midpoints"]
                    for check in ("setup", "hold")))


def controls():
    data = sweep.check()
    rows, gates, rejected = {}, [], []
    for corner in sweep.TAGS:
        for ppm in (0, sweep.STRESS):
            selected = []
            for r in data["rows"]:
                name = r["design"]
                if (r["grid_ps"] != 1 or r["phase_mode"] != "fixed" or r["guard_ppm"] != ppm
                        or r["corner"] != corner or not (r["family"] == "registered"
                                                        or name == "tile_compact" and r["k"] == 1)):
                    continue
                if r["period_ps"] is None:
                    rejected.append(dict(name=name, corner=corner, ppm=ppm, reason=r["reason"]))
                    continue
                meta = data["layouts"][name]
                p = lane(name, meta["area_um2"], r["period_ps"], r["k"])
                require(p["capture_ps"] == r["latency_ps"] and r["slack_fs"] >= 0
                        and r["capture_phase_ps"] == 0 and r["max_period_ps"] is None,
                        "unexpected bounded or shifted pipeline")
                selected.append(dict(p, sdf_available=corner not in meta["unavailable"],
                                     slack_fs=r["slack_fs"], limiter=r["limiter"]))
            rows[f"{corner}/{ppm}"] = dict(points=selected, **leaders(selected))
    nominal = {r["name"]: r for r in rows["tt/0"]["points"]}
    for path in sorted((HERE.parent / "gate/results").glob("pareto_*pipe*.json")):
        d = read(path)
        name = d["trial"]
        if name not in nominal or d["phase_ps"] != 0 or d["exit_code"] != 0:
            continue
        ctrl = nominal[name]
        route = read(HERE.parent / "route" / (name + ".json"))
        require(route["sha256"]["trial.json"] == d["trial_sha256"]
                and route["stage_widths"] == d["stage_widths"]
                and route["area_um2"] == ctrl["area_um2"] == d["area_um2"]
                and d["route_sha256"]["routed.v"] == data["layouts"][name]["netlist_sha256"],
                "gate case from another layout")
        for case in d["cases"].values():
            if case["tag"] != "tt":
                continue
            p = lane(name, ctrl["area_um2"], case["period_ps"], ctrl["depth"])
            gates.append(dict(p, source=path.name, words=case["words"],
                              eligible=gate_ok(case, d["stage_widths"], ctrl["period_ps"])))
    raw = read(LAB / "reports/arithmetic/results.json")
    dots = {}
    for corner in sweep.TAGS:
        options = []
        for key, layout in raw["layouts"].items():
            if layout["top"] not in ("dot4_pipe", "dot4cut_pipe"):
                continue
            cases = [r for r in raw["scenarios"] if r["pipe"] == key and r["corner"].startswith(corner)]
            period, = {r["baseline_ps"] for r in cases}
            info = layout["corners"][cases[0]["corner"]]
            require(layout["routed"] and not info["slew_or_cap_violations"]
                    and info["pulse"]["min_period_ps"] <= period
                    and all(m["slack_ps"] >= 0 for r in cases for m in r["pipe_checks"].values()),
                    "invalid dot timing")
            options.append(lane(layout["top"], layout["routed_area_um2"], period, 2))
        dots[corner] = dict(points=options, **leaders(options))
    return dict(tile_sta=rows, static_failures=rejected, dot_sta=dots,
                tt_gate=dict(samples=gates, **leaders([g for g in gates if g["eligible"]])))


def bundles(points, budget):
    """Enumerate multisets. A mix has ideal independent inputs and output queues."""
    def extend(start, group, area, rate):
        if group:
            yield group, area, rate
        for i in range(start, len(points)):
            p = points[i]
            cost = area + p["area_um2"]
            if cost <= budget:
                yield from extend(i, group + [p], cost, rate + Fraction(1, p["period_ps"]))
    yield from extend(0, [], 0, Fraction())


def describe(bundle):
    group, area, rate = bundle
    return dict(lanes=dict(Counter(p["name"] for p in group)), area_um2=area,
                effective_spacing_ps=float(1/rate))


def provision(points, period):
    """Round-robin clocking for identical copies, aggregate capacity for mixtures."""
    require(type(period) is int and period > 0, "invalid target period")
    area, n, _, p = min((math.ceil(row["period_ps"]/period) * row["area_um2"],
                          math.ceil(row["period_ps"]/period), row["name"], row) for row in points)
    mixed = min((b for b in bundles(points, area) if b[2] * period >= 1),
                key=lambda b: (b[1], -b[2]))
    return dict(period_ps=period, million_results_s=1e6/period,
                density_area_um2=leaders(points)["density"]["area_period"]/period,
                homogeneous=dict(name=p["name"], lanes=n, area_um2=area,
                                 lane_period_ps=n*period, capture_ps=p["depth"]*n*period),
                mixed=describe(mixed))


def completions(group, count):
    """Earliest source capture for each backlogged word with independent lane ports."""
    queue = [(p["capture_ps"], p["period_ps"]) for p in group]
    heapq.heapify(queue)
    for _ in range(count):
        at, period = heapq.heappop(queue)
        yield at
        heapq.heappush(queue, (at+period, period))


def target(points, area, depth, sizes):
    """Fastest conventional pool for each burst can differ from the steady winner."""
    options = list(bundles(points, area))
    best = max(options, key=lambda b: b[2])
    equal = max((b for b in options if len(set(p["name"] for p in b[0])) == 1),
                key=lambda b: b[2])
    times = {}
    for b in options:
        for n, t in enumerate(completions(b[0], max(sizes)), 1):
            if n in sizes and (n not in times or (t, b[1]) < (times[n][0], times[n][1][1])):
                times[n] = t, b
    burst = []
    for n in sizes:
        t, b = times[n]
        clocks = n + depth
        burst.append(dict(results=n, conventional=describe(b), last_capture_ps=t,
                          candidate_clocks=clocks, candidate_fill_and_drain=depth,
                          candidate_crossover_ps=t/(clocks-1),
                          candidate_strict_max_ps=(t-1)//(clocks-1)))
    return dict(area_um2=area, assumed_depth=depth, bursts=burst,
                density_crossover_ps=leaders(points)["density"]["area_period"]/area,
                mixed=describe(best), homogeneous=describe(equal))


def electrical_sample(name, d, useful, depth, energy_pj, passed, stress=False):
    src = d["source"]
    count = len(src["words"])
    require(count == useful + depth and useful > 0
            and src["words"][useful:] == [src["words"][useful-1]] * depth
            and energy_pj > 0 and d["corner"] == "tt", "inconsistent burst")
    t = src["period_ps"]
    read_ps = d["output"]["read_ps"]
    return dict(name=name, period_ps=t, passed=passed, stress=stress, accepted=useful,
                clocks=count, dummy_clocks=depth, simultaneous=max(0, useful-depth),
                read_ps=read_ps, last_read_ps=(useful-1)*t+read_ps,
                observation_ps=src["stop_ps"], energy_pj=energy_pj, pj_per_input=energy_pj/useful,
                burst_mean_mw=1000*energy_pj/src["stop_ps"])


def qualify(samples):
    """Veto a setting if any burst fails, even when the output bits were correct."""
    for s in samples:
        group = [p for p in samples if (p["name"], p["period_ps"]) == (s["name"], s["period_ps"])]
        nominal = any(not p["stress"] and p["passed"] for p in group)
        valid = nominal and all(p["passed"] for p in group)
        s["qualification"] = ("rejected" if not valid else "stress_sampled" if
                              any(p["stress"] for p in group) else "nominal_only")
        s["credited_results"] = s["accepted"] if valid else 0
        s["sample_pj_per_result"] = s["pj_per_input"] if valid else None
        s["observed_million_results_s"] = 1e6*s["accepted"]/s["observation_ps"] if valid else None


def electrical():
    folder = deep_verify.HERE
    data = read(folder / "results.json")
    checks = energy.check(folder)
    samples = [electrical_sample("pipe2d", data["pipe2d"], checks["useful_tiles"], 2,
                                 checks["pipe2d"]["total_pj"], True)]
    for path in sorted(folder.glob("pipe6_*.json")):
        row = deep_verify.verify(folder, path.stem)
        sample = electrical_sample("pipe6", row, row["energy"]["useful"], 6,
                                   row["energy"]["supply_energy_pj"], row["passed"], row["stress"])
        samples.append(dict(sample, q_misses=len(row["output"]["unsettled_q"]),
                            negative_slack_ps=row["negative_slack_ps"]))
    for stem in ("registered-dot", "registered-tile", "registered-tile-stress", "registered-tile-640"):
        row = registered.verify(stem)
        count = sum(c["launch"] is not None for c in row["output"]["capture"])
        samples.append(dict(electrical_sample("surf_dot" if "dot" in stem else "surf_tile",
                                               row, count, 3, row["energy_pj"], row["passed"],
                                               row.get("stress", False)), errors=row["errors"]))
    qualify(samples)
    return dict(samples=samples, common_occupied_indices=checks["occupied_root_indices"],
                occupied_reference_pj=checks["pipe2d"]["occupied_pj_per_cycle"],
                changed_reference_pj=checks["pipe2d"]["occupied_changed_pj_per_cycle"])


def compute():
    out = controls()
    tile = out["tile_sta"]["tt/0"]["points"]
    dot = out["dot_sta"]["tt"]["points"]
    placed = read(HERE / "placed.json")
    counts = placed["counts"]
    require(placed["design"] == "tiled_wave_reg" and placed["ports"] == 106
            and sum(counts.values()) == placed["physical_cells"]
            and counts["sky130_fd_sc_hd__dfxtp_1"] == 40 and counts["sky130_fd_sc_hd__dlxtn_1"] == 64
            and abs(sum(placed["occupied_um2"].values())-placed["cell_area_um2"]) < 1e-6,
            "invalid registered placement")
    out["electrical"] = electrical()
    out["targets"] = {}
    sizes = (1, 2, 4, 6, 9, 16, 32, 64, 256)
    for name, points in (("dot", dot), ("tile", tile)):
        routed = read(PHYS / f"surfing/registered_route/{'dot4' if name == 'dot' else 'tile'}_reg.json")
        area = round(routed["core_cell_area_um2"] + routed["boundary_area_um2"], 4)
        out["targets"]["routed_"+name] = target(points, area, 3, sizes)
    out["targets"]["placed_tile"] = target(tile, placed["cell_area_um2"], 3, sizes)
    out["targets"]["placed_tile"]["status"] = "placement_only"
    dot_power = read(PHYS / "power/results/b1/energy.json")
    out["power"] = []
    for name, p, period in [("dot4cut_pipe", dot_power["pipe"], dot_power["traffic"]["period_ps"])] + [
            (d.get("design", "compact_cut15"), d, d.get("period_ps", 0))
            for d in (read(PHYS / f) for f in ("power/results/tile/pipe_tt_3200/point.json",
                                                "power/pareto/results/registered/point.json",
                                                "power/pareto/results/grid/registered/point.json"))]:
        if not period:
            period = read(PHYS / "power/results/tile/summary.json")["tt"]["pipe"]["period_ps"]
        require(abs(period*p["total_w"]-p["pj_per_result"]) < 1e-5, "power units disagree")
        out["power"].append(dict(name=name, period_ps=period, pj_per_result=p["pj_per_result"],
                                 clock_pj=period*p["clock_w"], milliwatts=p["total_w"]*1000))
    out["rates"] = {}
    for label, points, pj in [("dot", dot, dot_power["pipe"]["pj_per_result"]),
                              ("tile", tile, out["electrical"]["occupied_reference_pj"])]:
        out["rates"][label] = [dict(provision(points, t), projected_power_mw=1000*pj/t)
                               for t in (480, 560, 600, 624, 640, 660, 680, 720, 800, 1000)]
    out["source_sha256"] = {str(p.relative_to(PHYS.parent)): sha256(p.read_bytes()).hexdigest()
                            for p in (HERE / "placed.json", EDA / "variation/pareto/inputs.json",
                                      LAB / "reports/arithmetic/results.json", deep_verify.HERE / "results.json")}
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = compute()
    archive = HERE / "results.json"
    if args.check:
        require(read(archive) == result, "stream report differs from current inputs")
    else:
        archive.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    for key, data in result["targets"].items():
        print(key, round(data["density_crossover_ps"], 3), "ps at equal density")
