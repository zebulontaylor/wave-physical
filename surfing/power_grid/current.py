"""Integrate the recorded ideal-source ngspice current in launch-aligned windows."""

from argparse import ArgumentParser
from bisect import bisect_right
import json
from pathlib import Path

from surfing.tile.trace import payload_sha256, read_raw

HERE = Path(__file__).resolve().parent
EVIDENCE = {
    "dot4_padfree": "padfree/evidence/routed_tt640",
    "dot4_pack134": "pack_rows/evidence/tt700",
    "dot4_folded": "folded_rc/evidence/routed_tt640",
    "folded680": "folded_rc/evidence/routed_tt680",
    "dot4_reg": "readout/registered-dot",
    "cut2_guide": "compact_rc/evidence/guide640_coupled",
    "heldout": "compact_rc/evidence/guide640_heldout",
    "complement": "compact_rc/evidence/guide640_complement",
    "split": "routed_pvt/guide_split",
    "tile640": "readout/registered-tile-640",
    "tile_reg": "readout/registered-tile",
}


def reference(key):
    return json.loads((HERE.parent / (EVIDENCE[key] + ".json")).read_text())


def integrate(time, ma, start, end):
    """Trapezoidal integral in mA ps, interpolating at both window edges."""
    if not time[0] <= start < end <= time[-1]:
        raise ValueError("current window exceeds simulation")

    def at(x):
        k = min(bisect_right(time, x), len(time)-1)
        return ma[k-1] + (ma[k]-ma[k-1]) * (x-time[k-1]) / (time[k]-time[k-1])

    points = [(start, at(start))]
    points.extend((t, i) for t, i in zip(time, ma, strict=True) if start < t < end)
    points.append((end, at(end)))
    return sum((b-a)*(x+y)/2 for (a, x), (b, y) in zip(points, points[1:]))


def verify(record, evidence):
    src = evidence["source"]
    n = len(src["words"])
    period = src["period_ps"]
    energy = evidence["energy_pj"] if "energy_pj" in evidence else n*evidence["energy_per_launch_pj"]
    total = (sum(record["period_ma"])*period + record["outside_ma_ps"])*evidence["supply_v"]/1000
    if (record["samples_sha256"] != evidence["samples_sha256"]
            or record["period_ps"] != period or len(record["period_ma"]) != n
            or record["route"] != evidence["annotation"]["route"]
            or record["passed"] != (evidence.get("verdict") == "pass" or evidence.get("passed", False))
            or abs(total-energy) > 1e-5 or abs(total-record["energy_pj"]) > 1e-5
            or record["peak_ma"] < max(record["period_ma"])):
        raise ValueError("current samples, route or energy do not match the burst")


def measure(path, evidence):
    src = evidence["source"]
    start, period = src["rise_ps"], src["period_ps"]
    edges = [start + j*period for j in range(len(src["words"])+1)]
    digest = payload_sha256(path)
    if digest != evidence["samples_sha256"]:
        raise ValueError(f"wrong waveform {path}")
    time, signals = read_raw(path, src["stop_ps"])
    ma = [-1000*v for v in signals["i(vdd)"]]
    periods = [integrate(time, ma, a, b)/period for a, b in zip(edges, edges[1:])]
    outside = integrate(time, ma, time[0], start) + integrate(time, ma, edges[-1], time[-1])
    energy = integrate(time, ma, time[0], time[-1])*evidence["supply_v"]/1000
    result = dict(samples_sha256=digest, route=evidence["annotation"]["route"],
                  passed=evidence.get("verdict") == "pass" or evidence.get("passed", False),
                  period_ps=period, period_ma=[round(x, 8) for x in periods],
                  peak_ma=round(max(ma), 6), peak_ps=round(time[ma.index(max(ma))], 3),
                  energy_pj=round(energy, 6), outside_ma_ps=round(outside, 6))
    verify(result, evidence)
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=EVIDENCE)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    print(json.dumps(measure(args.trace, reference(args.case)), indent=2))
