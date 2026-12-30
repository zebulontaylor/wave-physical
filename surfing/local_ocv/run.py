"""Measure device mismatch on the routed folded dot at TT, with a fixed guarded read."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from surfing import sweep
from surfing.folded_rc.run import BASE, aperture, measure, prepare, qualify, simulate, stage, summary
from surfing.local_ocv.models import probe, vary, verify

ROUTE = BASE.parent/"dot4_folded"
PERIOD = 680
READ = 1960


def clock(d, high):
    """Leave the root rises and input waveforms fixed while moving the falls."""
    src = d["source"]
    if not 30 < high < src["period_ps"]-30:
        raise ValueError("clock phases must exceed the source ramp")
    times = [src["rise_ps"] + i*src["period_ps"] for i in range(len(src["words"]))]

    def clk(width):
        return sweep.source("clk", "clk 0", times, float(width), [d["supply_v"]]*len(times))

    original = clk(src["period_ps"]/2)
    if d["deck"].count(original) != 1:
        raise ValueError("expected the nominal root clock")
    return dict(d, deck=d["deck"].replace(original, clk(high)),
                annotation=dict(d["annotation"], root_high_ps=high))


def simulate_sample(d, table, seed, dest, review=False, *, threshold_mv=None):
    d, expected = vary(d, table, seed, threshold_mv=threshold_mv)
    if not review:
        stage(d, dest)
        print(dest, d["annotation"]["devices"], "MOS", flush=True)
        simulate(dest)
    if ((dest/"run.sp").read_text() != d["deck"] or
            (dest/"local.spice").read_text() != d["cell_files"]["local.spice"]):
        raise ValueError(f"stale deck at {dest}")
    if (dest/"models.spice").read_bytes() != (dest.parent/"probe/models.spice").read_bytes():
        raise ValueError(f"model cache changed since simulation at {dest}")
    d["annotation"]["model_pins_sha256"] = sha256((HERE.parent/"models.sha256").read_bytes()).hexdigest()
    d["annotation"]["readback"] = verify((dest/"readback.txt").read_text(), expected)
    return d


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--seed", type=int, default=1, help="zero disables mismatch on per-device cards")
    p.add_argument("--high", type=int, default=PERIOD//2)
    p.add_argument("--stress", action="store_true")
    p.add_argument("--measure-only", action="store_true")
    args = p.parse_args()
    os.nice(max(0, 15-os.nice(0)))
    d = clock(prepare(ROUTE, PERIOD, read=READ, stress=args.stress), args.high)
    table = probe(d, args.dest/"probe")
    dest = args.dest/"dot"
    d = simulate_sample(d, table, args.seed, dest, args.measure_only)
    result = measure(d, dest)
    result["fixed_read_ps"] = result.pop("carry_read_ps")
    qualify(result)
    save(dest/"results.json", result)
    record = summary(result)
    record.update(stress=args.stress, launch=result["launch"], **aperture(d, dest, 1950))
    save(dest/"summary.json", record)
    print(result["verdict"], result["errors"], result["common_q_bands_ps"])
    return int(result["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
