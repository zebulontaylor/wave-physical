"""Audit a partitioned routed dot and estimate wire switching in the original dot and tile."""

import argparse
from collections import Counter
import json
from pathlib import Path

from surfing.extracted.network import pin_names
from surfing.matched_power import energy
from surfing.power_grid.current import integrate
from surfing.power_opt import parts, sense
from surfing.readout import registered
from surfing.reference import hd
from surfing.tile import trace


def windows(src):
    root, period = src["rise_ps"], src["period_ps"]
    if len(src["words"]) != 9 or len(set(src["words"][4:])) != 1:
        raise ValueError("expected six launches followed by three repeats")
    return dict(burst=(0, src["stop_ps"], 6),
                occupied=(root + 3*period, root + 6*period, 3),
                changed=(root + 3*period, root + 5*period, 2))


def wire(row, time, signals):
    """Count measured driver rises. Neighbor-static coupling is an estimate only."""
    meta = row["annotation"]
    path = registered.physical.BUILD / meta["route"]
    if hd.digest(path/"results.json") != meta["results_sha256"]:
        raise ValueError("different physical route")
    files = registered.read(path/"results.json")["sha256"]
    for filename in ("graph.json", "rc.json"):
        if hd.digest(path/filename) != files[filename]:
            raise ValueError(f"wrong {filename}")
    graph, rc = (registered.read(path/name) for name in ("graph.json", "rc.json"))
    names = pin_names(graph)
    results = {}
    ranges = windows(row["source"])
    for net, stats in rc.items():
        driver, = (pin for pin, role in graph["nets"][net].items() if role == "output")
        if driver in graph["ports"]:
            continue
        cell = driver.split(":")[0]
        bucket = sense.family("X"+cell[1:], graph["physical_kinds"][cell])
        rises = trace.edges(time, signals[names[driver].lower()], 0.9)["rise_ps"]
        tally = results.setdefault(bucket, Counter())
        tally["nets"] += 1
        for label, (a, b, n) in ranges.items():
            count = sum(a <= t < b for t in rises)
            tally[label+"_rises"] += count
            # fF × V² gives fJ. Each driver sees the full coupling when its neighbors hold.
            for source, suffix in (("ground_ff", "ground"), ("cap_ff", "stationary")):
                tally[f"{label}_{suffix}_pj"] += count * stats[source] * 1.8**2 / (n*1000)
    return {k: {label: round(x, 6) for label, x in v.items()} for k, v in sorted(results.items())}


def compare(original, split, source):
    """The unreset DFFs can resolve to different DC states before their first capture."""
    t, signals = original
    u, other = split
    if signals.keys() != other.keys() or t != u:
        raise ValueError("wrong probe traces or sample times")
    initial = []
    shifts = []
    start = source["rise_ps"] + source["period_ps"]
    errors = [(stamp, 1e6*abs(x-y)) for stamp, x, y in
              zip(t, signals["i(vdd)"], other["i(vdd)"], strict=True)]
    left, right, _ = windows(source)["occupied"]
    for pin, values in signals.items():
        if pin == "i(vdd)":
            continue
        if abs(values[0] - other[pin][0]) > .01:
            initial.append(pin)
        a = trace.edges(t, values, .9)
        b = trace.edges(u, other[pin], .9)
        for key in ("rise_ps", "fall_ps"):
            before, after = ([s for s in edge[key] if s >= start] for edge in (a, b))
            if len(before) != len(after):
                raise ValueError(f"changed pulse count on {pin}")
            shifts.extend(abs(x-y) for x, y in zip(before, after, strict=True))
    original = energy.integrate(t, signals["i(vdd)"], source)
    split = energy.integrate(u, other["i(vdd)"], source)
    deltas = [round(x-y, 6) for x, y in zip(split["root_intervals_pj"],
                                           original["root_intervals_pj"], strict=True)]
    return dict(original=original, split=split, initial_delta_gt_10mv=sorted(initial),
                crossings_from_ps=start, edges=len(shifts), max_shift_ps=round(max(shifts), 3),
                max_current_delta_ua=round(max(x for stamp, x in errors if stamp >= start), 6),
                occupied_delta_ua=round(max(x for stamp, x in errors if left <= stamp < right), 6),
                cycle_delta_pj=deltas)


def run(src, work, tile):
    row, deck, logic, counts, sensors = sense.model(src)
    d = registered.circuit(registered.physical.BUILD/"dot4_reg", 640, 303, -135)
    if d["deck"] != (src/"run.sp").read_text():
        raise ValueError("wrong reference deck")
    d["deck"] = deck
    d["cell_files"]["tight.spice"] = logic
    if deck != (work/"run.sp").read_text() or logic != (work/"tight.spice").read_text():
        raise ValueError("unexpected model for probed dot")
    for name, digest in row["includes_sha256"].items():
        if name != "tight.spice" and hd.digest(work/name) != digest:
            raise ValueError(f"changed {name}")
    currents = parts.project(work, independent=True)
    if sensors != sorted(currents):
        raise ValueError("incomplete probes")
    split = registered.collect(d, work)
    if not split["passed"]:
        raise ValueError(split["errors"])
    source = row["source"]
    t, voltages = trace.read_raw(src/"trace.raw", source["stop_ps"])
    u, signals = trace.read_raw(work/"trace.raw", source["stop_ps"])
    audit = compare((t, voltages), (u, signals), source)
    components = {
        name: {k: round(1.8*integrate(u, currents[k], a, min(b, u[-1]))/n, 8) for k in sensors}
        for name, (a, b, n) in windows(source).items()
    }
    big = registered.verify("registered-tile")
    if trace.payload_sha256(tile/"trace.raw") != big["samples_sha256"]:
        raise ValueError("different tile trace")
    result = dict(audit=audit, counts=counts, pj=components,
                  original_sha256=row["samples_sha256"], tile_sha256=big["samples_sha256"],
                  probes_sha256=trace.payload_sha256(work/"parts.raw"),
                  dot_wire=wire(row, t, voltages),
                  tile_wire=wire(big, *trace.read_raw(tile/"trace.raw", big["source"]["stop_ps"])),
                  measured={k: split[k] for k in ("source", "ngspice", "samples", "deck_sha256",
                                                 "samples_sha256", "includes_sha256", "coverage",
                                                 "passed", "energy_pj")})
    validate(result)
    return result


def validate(record):
    """Reject changes beyond a first-cycle difference in uninitialized output bits."""
    a = record["audit"]
    ref = registered.verify("registered-dot")
    if (record["original_sha256"] != ref["samples_sha256"]
            or record["tile_sha256"] != registered.verify("registered-tile")["samples_sha256"]
            or not record["measured"]["passed"] or record["measured"]["source"] != ref["source"]
            or a["original"]["total_pj"] != ref["energy_pj"]
            or abs(a["split"]["total_pj"] - ref["energy_pj"]) > .1
            or max(map(abs, a["cycle_delta_pj"][1:])) > .001
            or a["max_shift_ps"] > .1 or a["occupied_delta_ua"] > 2 or a["max_current_delta_ua"] > 15
            or set(a["initial_delta_gt_10mv"]) - {f"{p}{i}{q}" for i in range(10)
                                                 for p, q in (("out", ""), ("pin_xout", "_q"))}):
        raise ValueError("probe run changed the registered dot")
    for name, field in (("burst", "burst_pj_per_tile"), ("occupied", "occupied_pj_per_cycle"),
                        ("changed", "occupied_changed_pj_per_cycle")):
        if abs(sum(record["pj"][name].values()) - a["split"][field]) > 2e-6:
            raise ValueError(f"incomplete energy partition in {name}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument("tile", type=Path)
    p.add_argument("--src", type=Path, default=sense.SOURCE)
    args = p.parse_args()
    print(json.dumps(run(args.src, args.work, args.tile), indent=2, allow_nan=False))
