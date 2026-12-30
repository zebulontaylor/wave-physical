"""Project the eight-word bit-18 failure onto the corresponding ten-bit dot."""

import json
import sys
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean_tracking import design, run

# Retain both predecessors of the selected 256 result at launch index 2.
TILE_WORDS = [
    0xEB8810BE2935DED1,
    0x3C2BADA7E192212C,
    0x976172CF1220CE6E,
    0xE0818AC3F71F74A9,
    0x5FEAF4BAD9B94000,
    0xA8DA80668F5A3280,
    0x1009200B30034007,
    0x1009200B30034006,
]
MAPPING = {1206: 302, 1207: 303, 1204: 300, 1231: 308}


def circuit(period):
    reference = design.nominal(period)
    d = design.nominal(period, column=1, tile_words=TILE_WORDS)
    tile = design.connected.circuit("tail3_w095", period)
    _, ids = design.project_dot(tile, design.connected.circuit("dot4_cut2", period), 1)
    if d["graph"] != reference["graph"] or any(ids[p] != q for p, q in MAPPING.items()):
        raise ValueError("Different arithmetic cone on the second dot")

    def components(model):
        return [x for x in model["deck"].splitlines() if x.startswith(("X", "C", "R"))]

    if components(d) != components(reference):
        raise ValueError("Stimulus changed a component")
    return d


def characterize(inputs, assist, output, q, period):
    """Times in ps from launch 2. Inputs are the XOR's three half-supply events."""
    root = 200 + 2 * period
    ready = max(pair[0] for pair in inputs)
    end = min(pair[1] for pair in inputs)
    start, stop = assist
    result = {
        "inputs_ps": inputs,
        "assist_ps": assist,
        "all_ready_ps": ready,
        "data_overlap_ps": round(end - ready, 3),
        "with_fast_ps": round(min(stop, end) - max(start, ready), 3),
    }
    for x, y, peak in zip(output["rise_ps"], output["fall_ps"], output["peak_v"], strict=True):
        if 0 <= x - root - ready < period / 2:
            result.update(
                rise_ps=round(x - root, 3),
                width_ps=round(y - x, 3),
                peak_v=peak,
                rise_minus_assist_end_ps=round(x - root - stop, 3),
            )
    result["q_rise_90_ps"] = next(
        (round(x - root, 3) for x in q["90"]["rise_ps"] if ready <= x - root < ready + period), None
    )
    return result


def tile_reference(directory, period):
    """Read the same launch in the full TX4 experiment from its public crossings."""
    case = f"tail{period}_witness"
    r = json.loads((directory / f"{case}.json").read_bytes())
    samples = json.loads((directory / f"{case}_samples.json").read_bytes())
    if samples["words"] != TILE_WORDS or samples["period_ps"] != period:
        raise ValueError("Unexpected 64-bit burst")
    for key in ("samples_sha256", "deck_sha256", "includes_sha256", "graph_sha256"):
        if r[key] != samples[key]:
            raise ValueError(f"Mismatched full-tile {key}")

    def ps(pair):
        return [v / 1000 for v in pair]

    args = [ps(samples["data_fs"][i][2]) for i in (1206, 1207, 1204)]
    assist = ps(samples["fast_fs"][1231][2])
    q, out = r["q_thresholds"]["q18"], r["outputs"]["t1231"]
    observed = characterize(args, assist, out, q, period)
    return {
        "at_1500_accepted": r["accepted"],
        "samples_sha256": r["samples_sha256"],
        "deck_sha256": r["deck_sha256"],
        "includes_sha256": r["includes_sha256"],
        "response": observed,
        "output": out,
        "q": q,
        "q_aperture": r["aperture"],
        "missed_reset": r["data_gaps"]["missed_reset"],
        "relay1206_ps": [ps(pair) for pair in samples["data_fs"][1206]],
    }


def trial(period, saved=True, tile=None):
    d = circuit(period)
    folder = design.BUILD / f"witness_{period}"
    design.connected.simulate(d, design.PROFILE, folder, saved)
    measured, result, _, _ = run.observe(d, folder)
    edges = measured["edges"]
    root = edges["clk"]["rise_ps"][2]
    observed = []
    for i, want in ((302, 0), (303, 0), (300, 1)):
        pin = [f"t{i}", f"n{i}"]
        trace = edges[f"f{i}"]["rise_ps"][2]
        # An earlier missing pulse must not renumber launch 2.
        entries = [(t, w, b) for t, w, b in run.events(pin, edges) if abs(t - trace) < period / 2]
        if len(entries) != 1 or entries[0][2] != want:
            raise ValueError(f"Invalid launch 2 input on {i}")
        t, w, _ = entries[0]
        observed.append([round(t - root, 3), round(t + w - root, 3)])
        for k in pin:
            result["edges"][k] = edges[k]
    fast = result["edges"]["f308"] = edges["f308"]
    assist = [round(fast[event][2] - root, 3) for event in ("rise_ps", "fall_ps")]
    q = result["q_thresholds"]["q8"]
    point = characterize(observed, assist, edges["t308"], q, period)
    result.update(
        source=d["source"], tile_words_hex=[f"{w:016x}" for w in TILE_WORDS], response=point
    )
    if tile:
        full = tile_reference(tile, period)
        if full["includes_sha256"] != result["includes_sha256"]:
            raise ValueError("TX4 and TX2 decks used different libraries")
        result["tx4"] = full
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("period", choices=(440, 460, 480), type=int)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--tile", type=Path, help="compare the full-tile crossing archives here")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    record = trial(args.period, not args.simulate, args.tile)
    dest = args.out or design.BUILD / f"witness{args.period}.json"
    dest.write_text(json.dumps(record, indent=2, allow_nan=False) + "\n")
    print(dest, record["accepted"], record["response"])
