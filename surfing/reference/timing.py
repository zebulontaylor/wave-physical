"""Compare the nine failing TT captures against the same flops with cell capacitance."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.reference.measure import band, hd
from surfing.tile.trace import edges, payload_sha256, read_raw


def captures(case, failures):
    summary = json.loads((hd.HERE / "results" / f"{case}.json").read_text())
    directory = hd.BUILD / f"{case}_3200_15"
    raw = directory / "trace.raw"
    if payload_sha256(raw) != summary["trace_payload_sha256"]:
        raise ValueError(f"unexpected trace for {case}")
    schedule = json.loads((directory / "schedule.json").read_text())
    flops = {ff["Q"]: ff for ff in schedule["flops"].values()}
    t, signals = read_raw(raw, summary["stop_ps"])
    vdd, period = summary["supply_v"], summary["period_ps"]
    observations = []
    for k, bit in failures:
        pin = flops[f"q{bit}"]
        clk = edges(t, signals[pin["CLK"]], vdd/2)["rise_ps"][k+2]
        left, right = clk-period/2, clk+period

        def crossings(name):
            changes = edges(t, signals[pin[name]], vdd/2)
            return sorted(stamp for key in ("rise_ps", "fall_ps")
                          for stamp in changes[key] if left <= stamp < right)

        d = signals[pin["D"]]
        row, following = summary["results"][k:k+2]
        observations.append(dict(launch=k, bit=bit, pin_d=pin["D"], local_clk_ps=clk,
                                 expected=row["expected"] >> bit & 1,
                                 following=following["expected"] >> bit & 1,
                                 d_half_cycle_before=band(t, d, left, vdd)[0],
                                 d_at_clock=band(t, d, clk, vdd)[0],
                                 captured=row["actual"] >> bit & 1,
                                 d_crossings_ps=crossings("D"), q_crossings_ps=crossings("Q")))
    return dict(trace_payload_sha256=summary["trace_payload_sha256"], captures=observations)


def compare():
    baseline = "tile_cm3100_tt"
    reference = json.loads((hd.HERE / "results" / f"{baseline}.json").read_text())
    failures = [(row["launch"], bit) for row in reference["results"] for bit in range(40)
                if (row["actual"] ^ row["expected"]) >> bit & 1]
    return {case: captures(case, failures) for case in (baseline, baseline+"_cellrc")}


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))
