"""Compare fixed read offsets across saved bursts on one coupled tile."""

from argparse import ArgumentParser
from bisect import bisect_left
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.deck import BUILD, HERE, digest
from surfing.compact_rc.holdout import capture, graph
from surfing.tile.trace import payload_sha256, read_raw


def slack(result, time, values, center):
    """Measure the extra setup and hold beyond the two 20 ps read guards."""
    src, vdd = result["source"], result["supply_v"]
    openings, closings = [], []
    for i, word in enumerate(src["words"]):
        want = graph.reference("tile", word)
        root = src["rise_ps"] + i*src["period_ps"]
        index = bisect_left(time, root+center)
        for bit in range(40):
            pin = f"q{bit}"
            high = want >> bit & 1
            signal = values[pin]

            def valid(k):
                return signal[k] >= .9*vdd if high else signal[k] <= .1*vdd

            lo, hi = index-1, index
            if lo < 0 or hi >= len(time) or not valid(lo) or not valid(hi):
                return dict(missed_center=dict(launch=i, pin=pin))
            while lo and valid(lo-1):
                lo -= 1
            while hi+1 < len(time) and valid(hi+1):
                hi += 1
            openings.append((time[lo]-root, i, pin))
            closings.append((time[hi]-root, i, pin))
    a, i, first = max(openings)
    b, j, last = min(closings)
    band = [round(a, 3), round(b, 3)]
    if band not in result["common_q_bands_ps"]:
        raise ValueError("per-bit read band does not match the full-window intersection")
    return dict(band_ps=band, setup_ps=round(center-20-a, 3), hold_ps=round(b-center-20, 3),
                latest_valid=dict(launch=i, pin=first), earliest_loss=dict(launch=j, pin=last))


def compare(scratch, names, centers):
    reference = names[0]
    baseline = None
    rows = []
    for name in names:
        result = json.loads((HERE/f"evidence/{name}.json").read_text())
        annotation = result["annotation"]
        if not annotation["coupled"] or result["coverage"]["receivers"] != 40:
            raise ValueError(f"{name} requires a coupled tile")
        signature = (annotation["graph_sha256"], annotation["spef_sha256"],
                     result["includes_sha256"], result["supply_v"], result["temperature_c"],
                     result["source"]["period_ps"], result["data_offset_ps"], result["step_ps"])
        if baseline is None:
            baseline = signature
        if signature != baseline:
            raise ValueError(f"changed hardware or timing in {name}")
        raw = scratch/name/"trace.raw"
        if (digest(raw.with_name("run.sp")) != result["deck_sha256"] or
                payload_sha256(raw) != result["samples_sha256"]):
            raise ValueError(f"changed simulation in {name}")
        time, values = read_raw(raw, result["source"]["stop_ps"])
        probes = [capture(result, time, values, reference, c) for c in centers]
        if "fixed_capture" in result and result["fixed_capture"] not in probes:
            raise ValueError(f"missing or changed original read in {name}")
        for probe in probes:
            probe["guard_slack"] = slack(result, time, values, probe["center_ps"])
        rows.append(dict(case=name, original_errors=result["errors"],
                         samples_sha256=result["samples_sha256"], probes=probes))
    return rows


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+", help="start with the original reference burst")
    parser.add_argument("--centers", type=int, nargs="+", default=[1920, 1930, 1940])
    parser.add_argument("--scratch", type=Path, default=BUILD)
    args = parser.parse_args()
    print(json.dumps(compare(args.scratch, args.cases, args.centers), indent=2, allow_nan=False))
