"""Track launch-to-assist separation for each candidate over both input bursts."""

import json
import sys
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.relay_trim import deck
from surfing.tile.measure import expected
from surfing.tile.trace import edges, payload_sha256, read_raw


def capture(d, folder):
    raw = folder / "trace.raw"
    t, v = read_raw(raw, d["source"]["stop_ps"])
    g = d["graph"]
    truth = [expected(g, w) for w in d["source"]["words"]]
    rows = {}
    for n in deck.choose(g, "all"):
        i = n["id"]
        pulses = sorted(
            (x, sign)
            for p, sign in (("t", 1), ("n", -1))
            for x in edges(t, v[f"{p}{i}"], 0.9)["rise_ps"]
        )
        if [s > 0 for x, s in pulses] != [q[i] for q in truth]:
            raise ValueError(i)
        y = [round(1000 * x) * s for x, s in pulses]
        f = [round(1000 * x) for x in edges(t, v[f"f{i}"], 0.9)["rise_ps"]]
        low = [round(1000 * x) for x in edges(t, v[f"f{i}"], 0.18)["rise_ps"]]
        rows[str(i)] = [y, f, low]
    return {"samples_sha256": payload_sha256(raw), "rise_fs": rows}


def screen(trace, threshold):
    return [
        int(k)
        for k, (data, fast, low) in trace["rise_fs"].items()
        if all(abs(x) < t for x, t in zip(data, fast if threshold == 50 else low, strict=True))
    ]


def original(burst):
    key = "tt" if burst == "standard" else "carry"
    return f"routed_{key}640"


def capture_all(source, scratch, modes):
    cases = {}
    for burst in deck.INPUTS:
        d = deck.design("original", burst)
        for mode in ["original", *modes]:
            name = deck.case_id(mode, burst, False)
            folder = source / original(burst) if mode == "original" else scratch / name
            cases[name] = capture(d, folder)
    return cases


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("modes", nargs="+")
    p.add_argument("--scratch", type=Path, default=deck.DEFAULT)
    args = p.parse_args()
    result = capture_all(args.source, args.scratch, args.modes)
    (args.scratch / "phase.json").write_text(json.dumps(result, separators=(",", ":")) + "\n")
