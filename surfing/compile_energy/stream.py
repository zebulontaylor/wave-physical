"""Archive and reintegrate VDD from a passing compiled registered transient."""

import argparse
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path
import shutil
from struct import iter_unpack
from tempfile import TemporaryDirectory

from surfing.compile import emit
from surfing.compile_io import bench, check, inventory, schedule
from surfing.matched_power.energy import save_current
from surfing.readout import registered
from surfing.reference.measure import energy
from surfing.registered_pvt import limits
from surfing.tile import trace


def read(path):
    return json.loads(path.read_bytes())


def samples(row, graph):
    """Recover the useful input/output pairs and verify repeated drain words."""
    words = row["source"]["words"]
    n = row["useful"]
    if (not 0 < n <= len(words) - row["cycles"] or row["cycles"] < 1
            or any(w != words[n-1] for w in words[n:])
            or row["expected"] != [emit.evaluate(graph, w)[1] for w in words]):
        raise ValueError("wrong output, useful count or clocked drain")
    return list(zip(words[:n], row["expected"][:n], strict=True))


def validate(folder, row, graph):
    """Recheck local capture events and the archived electrical pass conditions."""
    pairs = samples(row, graph)
    period = row["source"]["period_ps"]
    ports = range(len(graph["outputs"]))
    pins = (folder / "pins.json").read_bytes()
    if sha256(pins).hexdigest() != row["events_sha256"]:
        raise ValueError("different local pin observations")
    d = dict(row, capture_q=[f"out{i}" for i in ports],
             capture_clocks=[f"pin_xout{i}_clk" for i in ports],
             pins=dict(q=[f"pin_xout{i}_d" for i in ports],
                       outputs=[[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in ports]))
    output = check.capture(d, json.loads(pins))
    launch = limits.launch(row["corner"], row["input"], period)
    if (row["verdict"] != "pass" or row["passed"] is not True or row["errors"]
            or launch != row["launch"] or not launch["passed"]
            or output != row["output"] or registered.capture_failure(output)
            or row["tail"]["quiet_ps"] <= 0 or not row["drivers"]["passed"]
            or row["drivers"]["failures"]
            or row["read_ps"] != period * row["cycles"] + row["read_delay_ps"]
            or row["source"]["high_ps"] != row["high_ps"]
            or set(row["core"]["errors"]) - {"q"}
            or row["coverage"] != row["core"]["coverage"]
            or row["quality"] != row["core"]["quality"]):
        raise ValueError("unqualified registered result")
    guard = check.core.GUARD_PS
    for delta, probes in zip((-guard, 0, guard), row["port_samples"], strict=True):
        origin = row["source"]["rise_ps"] + row["read_ps"] + delta
        for i, ((_, want), probe) in enumerate(zip(pairs, probes, strict=True)):
            if (probe["time_ps"] != origin + i*period or probe["bad_bits"]
                    or int(probe["unknown"], 16) or int(probe["high"], 16) != want
                    or int(probe["expected"], 16) != want):
                raise ValueError("missing or incorrect guarded read")
    for group in row["quality"].values():
        if group["groups"] and (group["observed_rises"] != group["expected_rises"]
                or group["incomplete_groups"]
                or group["min_peak"]["volts"] < round(row["supply_v"] * 0.9, 5)
                or group["max_reset"]["volts"] >= round(row["supply_v"] * 0.1, 5)):
            raise ValueError("incomplete pulse or reset")
    area = inventory.inventory(graph, folded=row["profile"] != "tight", weak=row["profile"] == "weak")
    if (area["graph_sha256"] != row["graph_sha256"]
            or area["cells"] != sum(row["cells"].values())
            or any(area[key] != row["annotation"][key]
                   for key in ("cell_area_um2", "core_cell_area_um2", "boundary_area_um2", "cells"))):
        raise ValueError("different graph or physical inventory")
    return area


def integrate(row, time, current):
    """Compare the same occupied clock intervals as matched_power at k <= 3."""
    src = row["source"]
    period = src["period_ps"]
    words = src["words"]
    useful = row["useful"]
    edges = [src["rise_ps"] + i*period for i in range(len(words)+1)]
    if (not len(time) == len(current) == row["samples"] or not time
            or not all(map(math.isfinite, (*time, *current))) or time[0] != 0
            or abs(time[-1] - src["stop_ps"]) > 0.001 or time[-1] <= edges[-1]
            or any(not 0 < b-a <= row["step_ps"]+0.001 for a, b in zip(time, time[1:]))):
        raise ValueError("bad supply trace")
    result = energy(time, current, row["supply_v"], edges)
    total = result["supply_energy_pj"]
    if total != row["energy_pj"]:
        raise ValueError("supply integral differs from original transient")
    intervals = result["root_intervals_pj"]
    # Wait for both the common three-cycle warmup and the first capture.
    # Clocked drain words consume energy but carry no additional results.
    occupied = list(range(max(3, row["cycles"]), useful))
    changed = [i for i in occupied if words[i] != words[i-1]]

    def mean(indices, factor=1):
        return round(factor * math.fsum(intervals[i] for i in indices)/len(indices), 6) if indices else None

    return dict(before_first_edge_pj=result["before_first_edge_pj"],
                root_intervals_pj=intervals[:-1], tail_pj=intervals[-1],
                drain_clocks=len(words)-useful, total_pj=total,
                burst_pj_per_launch=round(total/useful, 6),
                occupied_root_indices=occupied, occupied_changed_root_indices=changed,
                occupied_pj_per_cycle=mean(occupied), occupied_changed_pj_per_cycle=mean(changed),
                occupied_mw=mean(occupied, 1000/period))


def collect(graph, work, folder, route=None):
    """Regenerate the exact circuit and remeasure the original raw samples."""
    row = read(work / "results.json")
    src = row["source"]
    if (row["annotation"]["mode"] == "extracted") != (route is not None):
        raise ValueError("supply the same registered route for extracted runs")
    d = bench.design(graph, samples(row, graph), row["corner"], period=src["period_ps"],
                     capture=row["cycles"], read_ps=row["read_delay_ps"],
                     phase_ps=row["data_offset_ps"], high_ps=row["high_ps"], route=route,
                     folded=row["profile"] != "tight", weak=row["profile"] == "weak")
    area = validate(work, row, graph)
    with TemporaryDirectory() as tmp:
        # measure writes pin observations. Keep the source directory immutable.
        stage = Path(tmp)
        for path in [work / "run.sp", work / "run.log", work / "trace.raw", *work.glob("*.spice")]:
            (stage / path.name).symlink_to(path.resolve())
        if schedule.encode(check.measure(d, stage)) != schedule.encode(row):
            raise ValueError("different registered transient")
    t, waves = trace.read_raw(work / "trace.raw", src["stop_ps"])
    supply = waves["i(vdd)"]
    result = integrate(row, t, supply)
    folder.mkdir(parents=True)
    for name in ("results.json", "pins.json"):
        shutil.copyfile(work / name, folder / name)
    schedule.save(folder / "power.json", dict(
        area=area, energy=result, iv_sha256=save_current(folder / "current.iv.gz", t, supply),
        results_sha256=sha256((folder / "results.json").read_bytes()).hexdigest()))


def verify(graph, folder):
    row, report = (read(folder / name) for name in ("results.json", "power.json"))
    if sha256((folder / "results.json").read_bytes()).hexdigest() != report["results_sha256"]:
        raise ValueError("different registered report")
    if validate(folder, row, graph) != report["area"]:
        raise ValueError("different physical inventory")
    data = gzip.decompress((folder / "current.iv.gz").read_bytes())
    if len(data) != 16 * row["samples"] or sha256(data).hexdigest() != report["iv_sha256"]:
        raise ValueError("different saved currents")
    t, supply = zip(*iter_unpack("<dd", data))
    if integrate(row, t, supply) != report["energy"]:
        raise ValueError("changed energy result")
    return report["energy"]


def trim(row):
    """Propose one faster trial from measured pin margins. SPICE decides acceptance."""
    if row["passed"] is not True or row["errors"]:
        raise ValueError("need a passing training run")
    k, step = row["cycles"], row["step_ps"]
    period, high = row["source"]["period_ps"], row["high_ps"]
    capture, launch = row["output"]["margin_ps"], row["launch"]["slack_ps"]
    reserve = check.core.GUARD_PS
    # Each ps removed from the period costs k ps of setup. Keep one
    # additional simulation step on the narrowed trailing edge.
    target = period - (capture["setup"] - reserve) / k
    spacing = math.ceil(target / step) * step
    saved = period - spacing
    pulse = high - min(capture["high"], launch["tx_post"] - saved) + reserve + step
    width = max(math.ceil(pulse / step) * step, 80 + step)
    if (saved <= 0 or width >= high or width - spacing + 40 > row["data_offset_ps"]
            or not 80 < width < spacing - 80 or spacing < 240
            or min(capture["low"], launch["low"], launch["ext_post"], launch["tx_post"])
            - saved < reserve):
        raise ValueError("insufficient margin for simultaneous period and high-time reduction")
    # Preserve the read offset from the root one period after capture.
    delay = row["read_delay_ps"] - saved
    if not 0 < delay < 2*spacing:
        raise ValueError("proposed read outside the registered bench")
    return dict(period=spacing, high_ps=width, capture=k, phase_ps=row["data_offset_ps"],
                read_ps=delay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--record", type=Path, help="remeasure an existing compile_io transient")
    parser.add_argument("--route", type=Path, help="original registered route for --record")
    parser.add_argument("--trim", action="store_true",
                        help="propose faster bench.design settings from a passing training run")
    args = parser.parse_args()
    g = read(args.graph)
    if args.record:
        collect(g, args.record, args.archive, args.route)
    elif args.route:
        parser.error("--route requires --record")
    summary = verify(g, args.archive)
    if args.trim:
        summary = trim(read(args.archive / "results.json"))
    print(json.dumps(summary, indent=2))
