"""Compare nominal dot-product result pulses against the local timing edges."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.review import phase
from surfing.tile.trace import edges, events, payload_sha256, read_raw


RUNS = {"tt": "dot4", "ff": "dot4_ff", "ss": "dot4_ss",
        "v1b_tt": "v1b/dot4", "repair_ff": "repair/dot4_ff",
        "witness_tt": "witness/dot4_tt", "tapered_ff": "tapered/dot4_ff",
        "witness_repair_tt": "witness/dot4_tt_repair",
        "repair_ff_600": "repair/dot4_ff_period600"}


def observe(folder, archive):
    path = folder / "trace.raw"
    if payload_sha256(path) != archive["samples_sha256"]:
        raise ValueError(f"{folder}: samples differ from the archived circuit")
    time, signals = read_raw(path, archive["source"]["stop_ps"])
    phase.stored_edges(archive, time, signals)
    vdd = archive["supply_v"]
    clocks = {}
    for i, pair in enumerate(archive["pins"]["outputs"]):
        rails = events(pair, {pin: edges(time, signals[pin], vdd/2) for pin in pair})
        if rails != events(pair, archive["edges"]):
            raise ValueError(f"{folder}: pulse mismatch at output {i}")
        fast = "f" + pair[0][1:]
        clocks[fast] = [edges(time, signals[fast], vdd*f)["rise_ps"] for f in (.1, .5, .9)]
    result = dict(samples_sha256=archive["samples_sha256"], fast_ps=clocks)
    if "f474" in archive["edges"]:
        half = archive["source"]["period_ps"] / 2
        result["output8_inputs"] = {pin: edges(time, signals[pin], vdd/2)
                                    for pin in ("t464", "n464", "t466", "n466")}
        result["output8_peak_v"] = {
            pin: [round(max(v for t, v in zip(time, signals[pin]) if abs(t-mid) < half), 6)
                  for mid in clocks["f474"][1]] for pin in ("t474", "n474")}
    return result


def xor_timing(measured, archive):
    """Compare the timing pulse with the inputs to the final XOR of bit 8."""
    inputs = measured["output8_inputs"]
    if any(archive["edges"][pin] != trace for pin, trace in inputs.items()):
        raise ValueError("XOR inputs differ from archived data")
    if measured["fast_ps"]["f474"][1] != archive["edges"]["f474"]["rise_ps"]:
        raise ValueError("XOR timing input differs from archived data")
    windows = []
    for a, b, fast, word in zip(events(("t464", "n464"), inputs),
                                events(("t466", "n466"), inputs),
                                measured["fast_ps"]["f474"][0], archive["source"]["words"],
                                strict=True):
        close = min(a[0]+a[1], b[0]+b[1])
        value = (phase.run.graph.reference("dot4", word) >> 8) & 1
        if a[2] ^ b[2] != value:
            raise ValueError("wrong input polarity at bit 8")
        windows.append(dict(overlap_ps=round(close-max(a[0], b[0]), 3),
                            fast10_minus_close_ps=round(fast-close, 3)))
    if "failure" in archive and (
            [w["overlap_ps"] for w in windows] != archive["failure"]["input_overlap_ps"]):
        raise ValueError("overlap differs from failed trace")
    return windows


def compare(measured, archive):
    if measured["samples_sha256"] != archive["samples_sha256"]:
        raise ValueError("measurements use a different transient")
    deltas = [[] for _ in range(3)]
    source = archive["source"]
    results = [phase.run.graph.reference(archive["name"], w) for w in source["words"]]
    half = source["period_ps"] / 2
    missing = []
    for i, pair in enumerate(archive["pins"]["outputs"]):
        early, mid, late = measured["fast_ps"]["f"+pair[0][1:]]
        rails = events(pair, archive["edges"])
        used = []
        for j, (a, b, c, word) in enumerate(zip(early, mid, late, results, strict=True)):
            if not a < b < c:
                raise ValueError(f"ambiguous timing edge at output {i}")
            # A missing pulse can't shift all later associations by a launch.
            hits = [r for r in rails if abs(r[0]-b) < half]
            value = (word >> i) & 1
            if i == 8 and "output8_peak_v" in measured:
                peak = measured["output8_peak_v"][pair[1-value]][j]
                if "failure" in archive:
                    saved = archive["failure"]["peak_v"][pair[1-value]][j]
                else:
                    if len(hits) != 1:
                        raise ValueError("missing or repeated repaired pulse")
                    trace = archive["edges"][pair[1-value]]
                    saved = trace["peak_v"][trace["rise_ps"].index(hits[0][0])]
                if abs(peak-saved) > .000006 or (peak >= archive["supply_v"]/2) != bool(hits):
                    raise ValueError("peak disagrees with pulse count")
            if not hits:
                missing.append((i, j))
                continue
            if len(hits) != 1 or hits[0][2] != value:
                raise ValueError(f"wrong pulse at bit {i}, launch {j}")
            used.extend(hits)
            for values, crossing in zip(deltas, (a, b, c), strict=True):
                values.append(round(hits[0][0] - crossing, 3))
        if used != rails:
            raise ValueError(f"unmatched event at bit {i}")
    if "failure" in archive:
        stored = archive["failure"]["stored_words"]
        mismatch = [(8, j) for j, (word, q) in enumerate(zip(results, stored, strict=True))
                    if word ^ q == 1 << 8]
        if not missing or missing != mismatch:
            raise ValueError(f"unexpected failure pattern {missing}")
    elif missing or [min(deltas[1]), max(deltas[1])] != archive["levels"][-1]["data_minus_fast_ps"]:
        raise ValueError("phase mismatch at 50% of supply")
    return [dict(before=sum(x < 0 for x in d), events=len(d), range_ps=[min(d), max(d)])
            for d in deltas]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true", help="read nominal tile runner traces")
    args = parser.parse_args()
    data = {} if args.collect else json.loads((HERE / "corners.json").read_text())
    for corner, name in RUNS.items():
        archive = json.loads((phase.run.HERE / f"{name}.json").read_text())
        if args.collect:
            data[corner] = observe(phase.run.BUILD / name, archive)
        print(corner, "data before 10%, 50%, 90% of local timing rise",
              compare(data[corner], archive))
        if "output8_inputs" in data[corner]:
            print("bit 8", xor_timing(data[corner], archive))
    if args.collect:
        phase.BUILD.mkdir(exist_ok=True, parents=True)
        (phase.BUILD / "corners.json").write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
