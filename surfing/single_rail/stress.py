"""Stress a routed single-rail dot at its trained read delay.

Run from wave-physical with the routed variant and a passing trial.

python3 -B -m surfing.single_rail.stress build/surfing/p15_split/carry5 \
    build/surfing/p15_split/p1270 build/surfing/ns_stress/directed
"""

import argparse
from bisect import bisect_left
from math import isfinite
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from surfing.compile_dot.fast_dot import read, stimuli
from surfing.tile.trace import payload_sha256, read_raw
from surfing.wires.report import digest

from . import check, pulse_check, spice
from .evidence import inventory
from .route import write_json


DIRECTED = (
    # Repeat a dense result, then change just one operand bit.
    0xffff1111, 0x1fff1eee, 0x1fff1eee, 0x1fff1eef,
    # Change the low product by one to flip all ten sum bits. Swap the
    # operands at 512, then propagate the carry in reverse.
    0xfff14ff1, 0xfff14ff2, 0x4ff2fff1, 0x4ff1fff1,
    # Toggle the long XOR and carry paths into l0_259 and l0_236 on
    # the split-carry route. Repeat a high sum to exercise bit 8 reset.
    0xfa7bb5e4, 0xfffffbff, 0xfaf7c3d7, 0xfffffbff,
)


def random_words(count, seed):
    """Draw independent 32-bit operands from a local seeded generator."""
    if count < 1:
        raise ValueError("expected at least one random word")
    rng = Random(seed)
    reserved = {word for rows in stimuli().values() for word, _ in rows}
    reserved.update(DIRECTED)
    words = []
    while len(words) < count:
        word = rng.getrandbits(32)
        if word not in reserved:
            words.append(word)
    return words


def data_windows(meta, time, volts):
    """Locate the limiting D pins and retain guard misses even when X is correct."""
    launches, words = meta["launches_ps"], meta["words"]
    supply, guard = meta["supply_v"], meta["guard_ps"]
    limits, failures = [], []
    for index, stage in enumerate(meta["stages"]):
        # The pulse audit already reports missing or invalid clocks. Only
        # complete E pulses have an opening and closing edge to measure.
        gates = pulse_check.clocks(stage, launches, meta["period_ps"], time, volts,
                                   supply, lambda *_: None)
        windows = []
        for pulse in stage["pulses"]:
            if pulse["e"] not in gates or pulse["fast"] not in gates:
                continue
            pin = pulse["d"]
            for i, (bit, edges) in enumerate(zip(pulse["values"], gates[pulse["e"]], strict=True)):
                opening, rise, fall, closing = edges
                entry = dict(stage=index, pin=pin, launch=i, word=words[i], expected=bit)
                # Use the rail interval containing mid-E so a guard miss
                # still has a signed setup and hold margin.
                mid = (rise + fall) / 2
                band = check.settled(time, volts[pin], bit, mid, mid, supply)
                if band is not None:
                    setup, hold = opening - band[0], band[1] - closing
                    entry.update(setup_ps=round(setup, 3), hold_ps=round(hold, 3))
                    windows.append(entry)
                    if min(setup, hold) >= guard:
                        continue
                else:
                    entry.update(setup_ps=None, hold_ps=None)
                failures.append(entry)
        limits.append(dict(stage=index, measured=len(windows),
                           setup=min(windows, key=lambda w: w["setup_ps"], default=None),
                           hold=min(windows, key=lambda w: w["hold_ps"], default=None)))
    return limits, sorted(failures, key=lambda w: (w["launch"], w["stage"], w["pin"]))


def read_failures(meta, time, volts, report):
    """Identify individual wrong or indeterminate bits at the fixed read."""
    failures = []
    supply = meta["supply_v"]
    for i, (expected, observed) in enumerate(zip(report["expected_words"],
                                                report["observed_words"], strict=True)):
        if expected == observed:
            continue
        stamp = meta["launches_ps"][i] + report["read_ps"]
        # Match check.output_word, including the preceding sample when the
        # read time lands exactly on a transient sample.
        sample = bisect_left(time, stamp)
        for bit in range(10):
            pin = f"sum{bit}"
            want = (expected >> bit) & 1
            value = None
            if 0 < sample < len(time):
                before, after = volts[pin][sample - 1], volts[pin][sample]
                if min(before, after) >= .9 * supply:
                    value = 1
                elif max(before, after) <= .1 * supply:
                    value = 0
            if value == want:
                continue
            failures.append(dict(launch=i, word=meta["words"][i], bit=bit, pin=pin,
                                 expected=want, observed=value))
    return failures


def audit(meta, time, volts, read_ps):
    """Keep the full pulse and read checks, including internal failures."""
    if read_ps is None or not isfinite(read_ps) or read_ps <= 0:
        raise ValueError("a positive fixed read delay is required")
    report = pulse_check.audit(meta, time, volts, read_ps)
    limits, failures = data_windows(meta, time, volts)
    if len(failures) != report["errors"].get("d", 0):
        raise ValueError("D window count disagrees with pulse audit")
    report.update(words=list(meta["words"]), d_limits=limits, d_failures=failures,
                  read_failures=read_failures(meta, time, volts, report))
    return report


def run(variant, out, schedule, read_ps, words, *, corner="tt", step_ps=5, measure_only=False,
        seed=None):
    """Run one continuous burst with the given schedule and read, without fitting."""
    if read_ps is None or not isfinite(read_ps) or read_ps <= 0:
        raise ValueError("a positive fixed read delay is required")
    if "eval_ps" not in schedule:
        raise ValueError("expected a pulse relay schedule")
    variant, out = Path(variant), Path(out)
    words = list(words)
    if seed is not None and words != random_words(len(words), seed):
        raise ValueError("random words differ from the recorded seed")
    if measure_only:
        with TemporaryDirectory() as temp:
            meta = spice.prepare(variant, schedule, Path(temp) / "replay", words, corner, step_ps)
        if meta != read(out / "meta.json") or any(
                digest(out / name) != value for name, value in meta["sha256"].items()):
            raise ValueError(f"simulation inputs changed in {out}")
    else:
        meta = spice.prepare(variant, schedule, out, words, corner, step_ps)
        spice.simulate(out)
    raw = out / "trace.raw"
    report = audit(meta, *read_raw(raw, meta["stop_ps"]), read_ps)
    report.update(samples_sha256=payload_sha256(raw), sha256=meta["sha256"],
                  route_sha256=meta["route_sha256"], interconnect=meta["interconnect"],
                  corner=meta["corner"], step_ps=meta["step_ps"], supply_v=meta["supply_v"])
    if seed is not None:
        report["seed"] = seed
    path = out / "results.json"
    if measure_only:
        if read(path) != report:
            raise ValueError(f"measurement changed in {out}")
    else:
        write_json(path, report)
    return report


def trained(variant, trial):
    """Bind the stress burst to the qualified route, schedule and trained read."""
    result = read(trial / "results.json")
    route, parts = inventory(variant)
    if result["route"] != route or result["parts"] != parts:
        raise ValueError("the stress test requires the qualified route")
    training, fresh = result["training"], result["fresh"]
    if (result["verdict"] != "pass" or training["verdict"] != "pass" or
            fresh["verdict"] != "pass" or training["fixed_read"] or not fresh["fixed_read"] or
            training["read_ps"] != fresh["read_ps"] or training["step_ps"] != fresh["step_ps"]):
        raise ValueError("expected a passing training and fixed-read comparison")
    if result["schedule"] != read(trial / "schedule.json"):
        raise ValueError("the schedule changed after training")
    return result["schedule"], training["read_ps"], training["step_ps"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--random", type=int, metavar="COUNT", help="draw COUNT independent words")
    parser.add_argument("--seed", type=lambda s: int(s, 0), default=0x5eed)
    parser.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    schedule, delay, step = trained(args.variant, args.trial)
    words = DIRECTED if args.random is None else random_words(args.random, args.seed)
    report = run(args.variant, args.out, schedule, delay, words, step_ps=step,
                 measure_only=args.measure_only, seed=args.seed if args.random is not None else None)
    print(report["verdict"], report["errors"], "read", delay, "ps")
    for key in ("d_failures", "read_failures"):
        if report[key]:
            print(key, report[key][0])
    return int(report["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
