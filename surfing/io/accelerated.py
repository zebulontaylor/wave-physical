"""Load the 15-tap, 1.15 µm timing chain with shared transmitters and ANDs."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.io import fanout
from surfing.io.boundary import source
from surfing.pulses.sizing import tapered

WIDTH = "1.15"
TABLE = "pulses/cadence.json"
SS2450 = "pulses/fanout_ss_2450_1_15.json"


def profile(path=TABLE):
    return json.loads((fanout.SURF / path).read_text())["fanout"][WIDTH]


def deck(corner, n, path=TABLE):
    cfg = profile(path)[corner]
    period, v, step = cfg["period_ps"], cfg["supply_v"], cfg["step_ps"]
    if cfg["depth"] != 15 or set(cfg["root_width_ps"]) != {period / 2}:
        raise ValueError("expected the 15-tap 50% duty profile")
    text, meta = fanout.deck(corner, n, True, period, taper=True)
    first = cfg["root_ps"][0]
    old = meta["roots"]
    roots = [first + i * period for i in range(len(fanout.WORDS))]
    if roots[: len(cfg["root_ps"])] != cfg["root_ps"]:
        raise ValueError("loaded and standalone timing roots differ")

    def inputs(times):
        pulses = [(r + d, b) for r in times for d, b in ((0, 1), (period / 2, 0))]
        lines = [source("clk", 0, pulses, v)]
        for i in range(4):
            transitions = [
                (r - period // 5, (w >> i) & 1) for w, r in zip(fanout.WORDS, times) if r > times[0]
            ]
            lines.append(source(f"d{i}", 0, transitions, v))
        return lines

    for a, b in zip(inputs(old), inputs(roots), strict=True):
        if text.count(a) != 1:
            raise ValueError("missing stimulus")
        text = text.replace(a, b)
    stop = meta["stop"] + first - old[0]
    prev = fanout.STEP[corner]
    replacements = [
        (f"tran {prev}p {meta['stop']}p 0 {prev}p", f"tran {step}p {stop}p 0 {step}p"),
        (tapered(15, prefix="p"), tapered(15, prefix="p", wn=float(WIDTH))),
    ]
    for a, b in replacements:
        if text.count(a) != 1:
            raise ValueError("unexpected timing network")
        text = text.replace(a, b)
    return text, meta | {"roots": roots, "stop": stop}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--ss2450", action="store_true", help="use the longer SS interval")
    args = parser.parse_args()
    name, path = ("ss2450", SS2450) if args.ss2450 else ("accelerated", TABLE)
    fanout.sweep.fetch_models()
    dest = fanout.BUILD / f"{name}.json"
    fanout.BUILD = fanout.BUILD / name
    rows = []
    table = profile(path)
    for n in (4, 2):
        for corner in fanout.CORNERS:
            if corner not in table:
                continue
            text, meta = deck(corner, n, path)
            period = table[corner]["period_ps"]
            t, tr = fanout.simulate(corner, f"tx{n}_{period}", text, meta)
            row = dict(
                corner=corner,
                pairs=n,
                shared=True,
                period_ps=period,
                wire_um=0,
                extracted=False,
                deck_sha256=sha256(text.encode()).hexdigest(),
            )
            row.update(fanout.measure(corner, period, meta, t, tr))
            rows.append(row)
            print(corner, n, row["launch_to_data_ps"], row["data"]["width_ps"], flush=True)
    result = fanout.report(rows)
    result["step_ps"] = {c: table[c]["step_ps"] for c in table}
    result["wn_um"] = float(WIDTH)
    for p in (path, "io/accelerated.py"):
        result["source_sha256"][p] = sha256((fanout.SURF / p).read_bytes()).hexdigest()
    dest.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(dest)


if __name__ == "__main__":
    main()
