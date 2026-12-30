"""Measure the tapered timing chain in the connected inset dot product."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.lean import connected
from surfing.lean_pvt.signals import clocks
from surfing.optimized.rates import dump
from surfing.review.phase import stored_edges
from surfing.tile.measure import Reject, check_q, graph
from surfing.tile.trace import edges, read_raw
from surfing.trim.chain import WIDTHS, apply_trim

BUILD = HERE.parents[1]/"build/surfing/trim"
SETTINGS = {"tt": (480, 70), "ff": (304, 40), "ss": (2040, 120)}
PROFILE = "inset_gds"
KIND = "dot4_cut2"


def delays(d, t, v):
    """Record both assist edges against the same root rise, including startup."""
    half = d["supply_v"]/2
    roots = edges(t, v["clk"], half)["rise_ps"]
    out = {}
    for pin in ("b0_0", "b0_2", "b0_10", "f301"):
        trace = edges(t, v[pin], half)
        out[pin] = {key: [round(x-r, 3) for x, r in zip(trace[key], roots, strict=True)]
                    for key in ("rise_ps", "fall_ps")}
    return out


def aperture(d, t, v):
    """Check Q independently, even if an internal rail misses its reset."""
    pins, supply = d["pins"], d["supply_v"]
    outputs = [pin for pair in pins["outputs"] for pin in pair]
    traces = {pin: edges(t, v[pin], supply/2) for pin in pins["q"]+outputs}
    roots = edges(t, v["clk"], supply/2)["rise_ps"]
    expected = [graph.reference(d["name"], w) for w in d["source"]["words"]]
    try:
        stored_edges(dict(pins=pins, edges=traces, supply_v=supply), t, v)
    except ValueError as e:
        return dict(q_passed=False, reason=str(e))
    # A window with 20 ps guard on both sides contains a grid point. Once
    # inside, intersect the stable sample bounds across every launch.
    for delay in range(20, int(t[-1]-roots[-1]), 20):
        try:
            q = check_q(t, v, traces, pins, expected, [r+delay for r in roots], supply)
        except Reject:
            continue
        windows = [(x["stable_ps"][0]-r, x["stable_ps"][1]-r)
                   for x, r in zip(q, roots, strict=True)]
        lo, hi = round(max(a for a, b in windows), 3), round(min(b for a, b in windows), 3)
        point = 3*d["source"]["period_ps"]
        result = dict(raw_read_ps=[lo, hi], center_ps=round((lo+hi)/2, 3),
                      three_period_guard_ps=[round(point-lo, 3), round(hi-point, 3)],
                      stored_words=[x["word"] for x in q], q_passed=hi-lo >= 40)
        if result["q_passed"]:
            result["guarded_read_ps"] = [round(lo+20, 3), round(hi-20, 3)]
        return result
    return dict(q_passed=False, reason="No common Q sample on the 20 ps grid")


def measure(corner, code, folder, saved, period=None):
    nominal, offset = SETTINGS[corner]
    period = nominal if period is None else period
    if period <= 0:
        raise ValueError("Need a positive launch interval")
    d = connected.design.drive(connected.circuit(KIND, period, corner), offset)
    d = apply_trim(d, code)
    connected.simulate(d, PROFILE, folder, saved=saved)
    t, v = read_raw(folder/"trace.raw", d["source"]["stop_ps"])
    q = aperture(d, t, v)
    delay = q.get("center_ps", 3*period)
    r = connected.measure_design(d, KIND, PROFILE, folder, 3, delay-3*period)
    keys = ("source", "step_ps", "supply_v", "temperature_c", "ngspice", "samples",
            "samples_sha256", "deck_sha256", "includes_sha256", "graph_sha256",
            "supply_energy_pj", "accepted", "failure", "launch_guard_passed", "guard_ps")
    result = {key: r[key] for key in keys if key in r}
    gaps = r["data_gaps"]
    result.update(corner=corner, code=code, offset_ps=offset, q=q,
                  clocks=clocks(d, t, v), assist_from_root_ps=delays(d, t, v),
                  wrong_sequences=gaps["wrong_sequences"], missed_reset=gaps["missed_reset"],
                  worst_reset=max(gaps["worst_by_cell"].values(), key=lambda x: x["residual_v"]),
                  pulses_passed="outputs" in r)
    if r["accepted"]:
        if not q["q_passed"]:
            raise ValueError("Connected measurement and Q aperture disagree")
        result["min_assist_overlap_ps"] = min(x["with_fast"]["ps"] for x in r["limits"].values())
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("corner", choices=SETTINGS)
    p.add_argument("code", choices=WIDTHS)
    p.add_argument("--period", type=int, help="override launch interval in ps")
    p.add_argument("--saved", type=Path, help="check a matching simulation directory")
    args = p.parse_args()
    name = f"full_{args.corner}_{args.code}"
    if args.period:
        name += f"_{args.period}"
    folder = args.saved or BUILD/name
    if not args.saved:
        folder.mkdir(parents=True, exist_ok=False)
    result = measure(args.corner, args.code, folder, bool(args.saved), args.period)
    path = BUILD/(name+".json")
    dump(path, result)
    print(path, result["q"], result.get("failure"))
    return int(not result["accepted"])


if __name__ == "__main__":
    raise SystemExit(main())
