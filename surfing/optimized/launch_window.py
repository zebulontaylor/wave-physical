"""Check source timing on a loaded TX4 bank and complete connected tiles."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.io import accelerated, fanout
from surfing.io.boundary import edges, interval, pulse_times
from surfing.tile.trace import edges as pulse_edges


def load(period):
    base = HERE.parents[1] / f"build/surfing/optimized-screen-tt-{period}"
    fanout.BUILD = base / "tx"
    dest = base / "tx/tt"
    deck, meta = accelerated.deck("tt", 4, base / "timing.json")
    if (dest / "tx4.sp").read_text() != deck:
        raise ValueError(f"stale TX4 deck at {period} ps")
    t, tr = fanout.read("tt", meta)
    apertures = []
    for i, name in enumerate(meta["pins"][0]):
        pulses = pulse_times(t, tr[name], len(fanout.WORDS), name)
        for j, (rise, fall) in enumerate(pulses[:-1]):
            if not ((fanout.WORDS[j] ^ fanout.WORDS[j+1]) >> i & 1):
                continue
            midpoint = meta["roots"][j+1] - period//5
            apertures.append(dict(launch=j, input=i, input_mid_ps=midpoint,
                                  root_to_tap_ps=round(rise-meta["roots"][j], 3),
                                  tap_fall_ps=round(fall, 3), clearance_ps=round(midpoint-fall, 3)))
    worst = min(apertures, key=lambda x: x["clearance_ps"])
    row = dict(period_ps=period, deck_sha256=sha256(deck.encode()).hexdigest(),
               samples_sha256=sha256((dest / "trace.dat").read_bytes()).hexdigest(),
               root_to_tap_ps=interval(p["root_to_tap_ps"] for p in apertures),
               input_clearance_ps=interval(p["clearance_ps"] for p in apertures),
               slew_start_clearance_ps=round(worst["clearance_ps"]-15, 3), earliest=worst)
    timing = accelerated.profile(base / "timing.json")["tt"]
    if "rejected" in timing:
        row["chain_rejection"] = timing["rejected"]
    faults = []
    for prefix, info in meta["pairs"].items():
        for bit, suffix in enumerate(("f", "t")):
            label = prefix + suffix
            expected = info["bits"].count(str(bit))
            try:
                pulse_times(t, tr[label], expected, label)
            except ValueError as err:
                pulses = pulse_edges(t, [1.8*x for x in tr[label]], .9)
                faults.append(dict(pin=label, expected=expected, error=str(err), **pulses))
    row["invalid_rails"] = len(faults)
    if faults:
        row["example"] = faults[0]
    try:
        measurement = fanout.measure("tt", period, meta, t, tr)
    except ValueError as err:
        row["rejection"] = str(err)
    else:
        row["first_and_recovery_ps"] = measurement["min_recovery_margin_ps"]
    return row


def tile(corner, period, *, original=False):
    from surfing.compact.run import input_margins
    from surfing.optimized.archive import demand, design_for
    from surfing.optimized.run import BUILD
    from surfing.tile.trace import payload_sha256, read_raw
    name = f"tile_taper_wn1.15_{period}ps"
    path = HERE if original else HERE / "rates"
    r = json.loads((path / f"fanout_{corner}_{name}.json").read_bytes())
    d = design_for(r)
    base = BUILD / "fanout" / corner / name if original else BUILD / "rates" / corner / f"{period}ps"
    raw = base / "trace.raw"
    demand(r["samples_sha256"] == payload_sha256(raw), "different waveform")
    guards = input_margins(d, *read_raw(raw, d["source"]["stop_ps"]))
    return dict(corner=corner, period_ps=period, samples_sha256=r["samples_sha256"], **guards)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tiles", action="store_true", help="use the complete connected tile traces")
    if parser.parse_args().tiles:
        from surfing.optimized.rates import READS
        rows = [tile(c, p, original=True) for c, p in (("tt", 800), ("ff", 550), ("ss", 2450))]
        rows.extend(tile(c, p) for c, p in READS)
        path = HERE / "rates" / "input_margins.json"
    else:
        rows = [load(period) for period in (520, 480, 460, 450, 430, 420, 400, 360)]
        path = HERE / "rates" / "launch_window.json"
    path.write_text(json.dumps(rows, indent=2, allow_nan=False) + "\n")
    print(path)
