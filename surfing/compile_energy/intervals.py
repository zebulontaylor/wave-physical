"""Separate occupied root intervals from fill and final settling in compiled bursts."""

import argparse
import json
from math import ceil, isfinite
from pathlib import Path

from surfing.reference.measure import energy
from surfing.tile.trace import payload_sha256, read_raw


def record(folder):
    result = json.loads((folder/"results.json").read_text())
    source = result["source"]
    trace = folder/"trace.raw"
    if result["samples_sha256"] != payload_sha256(trace) or result["verdict"] != "pass":
        raise ValueError("expected a passing report with its original samples")
    times, volts = read_raw(trace, source["stop_ps"])
    return integrate(result, times, volts["i(vdd)"])


def integrate(result, times, current):
    """Partition an unregistered, undrained burst from saved ps/A samples."""
    source = result["source"]
    if (result["verdict"] != "pass" or result["errors"]
            or not len(times) == len(current) == result["samples"]
            or not times or times[0] != 0 or abs(times[-1]-source["stop_ps"]) > .001
            or not all(map(isfinite, (*times, *current)))
            or any(not 0 < b-a <= result["step_ps"]+.001 for a, b in zip(times, times[1:]))):
        raise ValueError("invalid transient or failing burst")
    period = source["period_ps"]
    n = len(source["words"])
    edges = [source["rise_ps"] + i*period for i in range(n+1)]
    if edges[-1] >= times[-1]:
        raise ValueError("missing final complete interval")
    draw = energy(times, current, result["supply_v"], edges)
    if result["energy_pj"] != draw["supply_energy_pj"]:
        raise ValueError("current integration disagrees with the recorded burst")
    cycles = draw["root_intervals_pj"]
    # Count complete launch periods starting on or after the first good read.
    start = ceil(result["read_ps"]/period)
    return dict(samples_sha256=result["samples_sha256"], before_pj=draw["before_first_edge_pj"],
                cycles_pj=cycles[:-1], tail_pj=cycles[-1], occupied_start=start,
                occupied_pj=round(sum(cycles[start:n])/(n-start), 6) if start < n else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    args = parser.parse_args()
    print(json.dumps([record(folder) for folder in args.runs], indent=2))
