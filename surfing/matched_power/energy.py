"""Reintegrate TT tile supply currents and compare the two six-word transients."""

import argparse
import gzip
from hashlib import sha256
import json
import math
from pathlib import Path
from struct import iter_unpack, pack
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.matched_power import measure
from surfing.readout import registered
from surfing.reference import hd
from surfing.reference.measure import energy
from surfing.tile import trace

VDD = 1.8
USEFUL = 6
OCCUPIED = range(3, 6)


def save_current(path, time, current):
    """Keep the raw double precision ps/A pairs independently of host byte order."""
    data = b"".join(pack("<dd", t, i) for t, i in zip(time, current, strict=True))
    path.write_bytes(gzip.compress(data, mtime=0))
    return sha256(data).hexdigest()


def integrate(time, current, source):
    period = source["period_ps"]
    count = len(source["words"])
    # One final boundary after the last complete period separates the quieting
    # circuit from the clocked intervals. It does not drive another clock.
    bounds = [source["rise_ps"] + i * period for i in range(count + 1)]
    if (
        len(time) != len(current)
        or not all(map(math.isfinite, (*time, *current)))
        or time[0] != 0
        or abs(time[-1] - source["stop_ps"]) > 0.001
        or any(not 0 < b - a <= 5.001 for a, b in zip(time, time[1:]))
        or time[-1] <= bounds[-1]
    ):
        raise ValueError("bad current trace or transient span")
    measured = energy(time, current, VDD, bounds)
    cycles = measured["root_intervals_pj"]
    occupied = sum(cycles[i] for i in OCCUPIED) / len(OCCUPIED)
    changed = sum(cycles[i] for i in (3, 4)) / 2
    burst = measured["supply_energy_pj"]
    # Check the partition against a single pass over the original samples.
    total = -VDD * math.fsum((time[j] - time[j-1]) * (current[j] + current[j-1]) / 2
                             for j in range(1, len(time)))
    if abs(total - burst) > 0.000001:
        raise ValueError("root partition changed the energy integral")
    peak = min(range(len(current)), key=current.__getitem__)
    return dict(
        before_first_edge_pj=measured["before_first_edge_pj"],
        root_intervals_pj=cycles[:-1],
        tail_pj=cycles[-1],
        total_pj=burst,
        peak_sample_ps=round(time[peak], 6),
        peak_sample_mw=round(-VDD * current[peak] * 1000, 6),
        burst_mean_mw=round(1000 * total / (time[-1] - time[0]), 6),
        burst_pj_per_tile=round(burst / USEFUL, 6),
        occupied_pj_per_cycle=round(occupied, 6),
        occupied_changed_pj_per_cycle=round(changed, 6),
        occupied_changed_mw=round(1000 * changed / period, 6),
        occupied_mw=round(1000 * occupied / period, 6),
    )


def direct():
    row = registered.verify("registered-tile")
    if not row["passed"] or row.get("insertion_ps", 0) or row["source"]["period_ps"] != 624:
        raise ValueError("expected passing TT 624 ps direct clock")
    keys = ("source", "samples", "samples_sha256", "deck_sha256", "includes_sha256", "step_ps",
            "data_offset_ps", "high_ps", "ramp_ps", "supply_v", "temperature_c", "corner", "ngspice")
    return dict(
        {k: row[k] for k in keys},
        output_load_ff=row["interface"]["output_load_ff"],
        read_ps=row["output"]["read_ps"],
        common_ps=row["output"]["common_ps"],
        reported_pj=row["energy_pj"],
    )


def archive_direct(work, out):
    row = direct()
    raw = work / "trace.raw"
    if (hd.digest(work / "run.sp") != row["deck_sha256"]
            or trace.payload_sha256(raw) != row["samples_sha256"]):
        raise ValueError("direct samples differ from registered tile")
    t, waves = trace.read_raw(raw, row["source"]["stop_ps"])
    row["iv_sha256"] = save_current(out / "tile624.iv.gz", t, waves["i(vdd)"])
    return row


def replay(folder, name, row):
    data = gzip.decompress((folder / f"{name}.iv.gz").read_bytes())
    if sha256(data).hexdigest() != row["iv_sha256"] or len(data) != 16 * row["samples"]:
        raise ValueError(f"changed current samples for {name}")
    times, supply = zip(*iter_unpack("<dd", data))
    return integrate(times, supply, row["source"])


def comparison(folder, control, surfing):
    measure.validate(control)
    if {k: v for k, v in surfing.items() if k != "iv_sha256"} != direct():
        raise ValueError("wrong direct tile reference")
    for key in ("supply_v", "corner", "temperature_c", "step_ps", "output_load_ff", "ramp_ps",
                "data_offset_ps", "ngspice"):
        if control[key] != surfing[key]:
            raise ValueError(f"mismatch in {key}")
    for include in ("hd.spice", "models.spice"):
        if control["includes_sha256"][include] != surfing["includes_sha256"][include]:
            raise ValueError(f"different device model {include}")
    words = registered.operands("tile")
    if (len(words) != USEFUL or [i for i in OCCUPIED if words[i] != words[i-1]] != [3, 4]):
        raise ValueError("unexpected traffic")
    for row, drain in [(control, 2), (surfing, 3)]:
        if row["source"]["words"] != words + [words[-1]] * drain:
            raise ValueError("different launches or drain")
    baseline = replay(folder, "pipe2d", control)
    candidate = replay(folder, "tile624", surfing)
    if candidate["total_pj"] != surfing["reported_pj"]:
        raise ValueError("incorrect direct VDD integral")
    interval = surfing["source"]["period_ps"]
    lanes = math.ceil(control["source"]["period_ps"] / interval)
    return dict(
        useful_tiles=USEFUL,
        occupied_root_indices=list(OCCUPIED),
        occupied_changed_root_indices=[3, 4],
        pipe2d=baseline,
        tile624=candidate,
        pipe2d_equal_rate_projection=dict(
            lanes=lanes, period_per_lane_ps=lanes * interval,
            aggregate_period_ps=interval,
            occupied_mw=round(1000 * baseline["occupied_pj_per_cycle"] / interval, 6),
            occupied_changed_mw=round(1000 * baseline["occupied_changed_pj_per_cycle"] / interval, 6),
        ),
        tile624_over_pipe2d={
            key: round(candidate[key] / baseline[key], 6)
            for key in ("burst_pj_per_tile", "occupied_pj_per_cycle", "occupied_changed_pj_per_cycle",
                        "occupied_mw")
        },
    )


def check(folder):
    rows = json.loads((folder / "results.json").read_bytes())
    result = comparison(folder, rows["pipe2d"], rows["tile624"])
    if result != rows["energy"]:
        raise ValueError("different energy result")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", nargs=2, type=Path, metavar=("PIPE2D", "TT624"),
                        help="measure a pipe2d run and the archived registered tile trace")
    parser.add_argument("--period", type=int, default=2385, help="record a different control period")
    parser.add_argument("--out", type=Path, default=HERE)
    args = parser.parse_args()
    if args.record:
        args.out.mkdir(exist_ok=True, parents=True)
        a, time, current = measure.collect(args.record[0], args.out, args.period)
        a["iv_sha256"] = save_current(args.out / "pipe2d.iv.gz", time, current)
        b = archive_direct(args.record[1], args.out)
        summary = comparison(args.out, a, b)
        rows = dict(pipe2d=a, tile624=b, energy=summary)
        (args.out / "results.json").write_text(json.dumps(rows, indent=2, allow_nan=False) + "\n")
    print(json.dumps(check(args.out), indent=2))
