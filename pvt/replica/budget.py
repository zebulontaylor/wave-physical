"""Compare root clock edges with the routed two-cycle and pulse requirements."""

from pathlib import Path
import json
from math import ceil
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build/pvt/replica"
LIB = ROOT / "build/pvt/lib"
INPUTS = HERE.parent / "datapath/tile_cm3100.json"
MANIFEST = HERE.parent / "lib/manifest.json"
sys.path.insert(0, str(ROOT))
from pvt.datapath.grid import DRIFT, JITTER


def error_fs(duration_fs):
    return 1000 * (JITTER + ceil(duration_fs * DRIFT / 1_000_000_000))


def margins(row, pairs):
    """Bound both polarities and consecutive cycles, with independent duration errors."""
    if (len(pairs) < 3 or any(a >= b for a, b in pairs)
            or any(b >= c for (_, b), (c, _) in zip(pairs, pairs[1:]))):
        raise ValueError("need at least three complete pulses in fs")
    high = [b - a for a, b in pairs]
    low = [c - b for (_, b), (c, _) in zip(pairs, pairs[1:])]
    periods = [c - a for (a, _), (c, _) in zip(pairs, pairs[1:])]
    shortest = [p - error_fs(p) for p in periods]
    short = min(shortest)
    long = max(p + error_fs(p) for p in periods)
    hmin = min(h - error_fs(h) for h in high)
    lmin = min(l - error_fs(l) for l in low)
    # The divider bench times its input relative to capture zero's local rise.
    # A root falling-edge drive must also wait for the launch leaf to sample.
    launch_hold = row["launch_hold_fs"] + row["capture_latency_fs"]
    before = min(l - error_fs(h) - error_fs(p) for l, h, p in zip(low, high[:-1], periods))
    slack = dict(setup=min(a + b for a, b in zip(shortest, shortest[1:])) - row["setup_ps"] * 1000,
                 hold=row["max_period_ps"] * 1000 - long,
                 internal=short - row["internal_ps"] * 1000,
                 directional=short - row["directional_min_period_ps"] * 1000,
                 high=hmin - row["pulse_fs"]["high"], low=lmin - row["pulse_fs"]["low"],
                 launch_setup=before - row["launch_setup_fs"], launch_hold=hmin - launch_hold)
    if row["slew_or_cap_violations"]:
        raise ValueError("tile has slew or capacitance violations")
    passed = min(slack.values()) >= 0 and min(slack["launch_setup"], slack["launch_hold"]) > 0
    return dict(period_fs=[min(periods), max(periods)], min_high_fs=min(high), min_low_fs=min(low),
                slack_fs=slack, passed=passed)


def load():
    tile = json.loads(INPUTS.read_bytes())
    libs = json.loads(MANIFEST.read_bytes())["corners"]
    rows = tile["corners"]
    if (tile["cycles"] != 2 or tile["phase_ps"] or tile["jitter_ps"] != JITTER
            or tile["drift_ppm"] != DRIFT or rows.keys() != libs.keys()
            or any(rows[k]["lib_sha256"] != v["sha256"] or rows[k]["in_range"] != v["in_range"]
                   for k, v in libs.items())):
        raise ValueError("unexpected calibration inputs")
    return libs, rows
