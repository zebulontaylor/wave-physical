#!/usr/bin/env python3
"""Reconstruct accepted products and check every launch, write and consumer transfer."""

from argparse import ArgumentParser
from collections import deque
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from gate.check import reference, read
from gate.elastic.prepare import digest, TILES, CORNERS

MODES = ("root", "matched", "falling")
MASK = (1 << 64) - 1


def schedule():
    # Reset, valid offer and consumer ready at the root rising edge.
    for count, bits in [(2, "100"), (10000, "011"), (4, "001"),
                        (2, "010"), (32, "000"), (2, "001"),
                        (5, "010"), (1, "101"), (2, "010"), (1, "100")]:
        for _ in range(count):
            yield tuple(int(b) for b in bits)
    for j in range(16384):
        yield 0, int(j % 29 < 24), int(j % 127 >= 17 and j % 7 != 0)
    for _ in range(8):
        yield 0, 0, 1


def advance(x):
    x ^= (x << 13) & MASK
    x ^= x >> 7
    return x ^ ((x << 17) & MASK)


def score(lines, mode, spec):
    period = spec["period_ps"] * 1000
    pending = deque()
    writes = {}
    state = 0xd1b54a32d192ed03
    accepted = epoch = ordinal = dropped = held = 0
    latencies, changes = [], []
    first = {}
    mismatch = {"launch": 0, "write": 0, "transfer": 0, "stalled": 0}
    workload = hashlib.sha256()
    previous = None
    fall = None
    peak = 0

    def compare(where, actual, expected, k):
        if int(actual, 16) != expected:
            mismatch[where] += 1
            first.setdefault(where, dict(launch=k, expected=f"{expected:x}", got=actual))

    for i, (rst, valid, ready) in enumerate(schedule()):
        try:
            (m, index, when, flags, data, sampled, result, payload, reserved,
             rise, negative, early, late) = next(lines).split()
        except (ValueError, StopIteration):
            raise ValueError(f"malformed or missing mode {mode} cycle {i}") from None
        if (int(m), int(index)) != (mode, i):
            raise ValueError(f"wrong trace index {m} {index}")
        if previous is not None:
            if int(when) != previous + period or int(rise) != spec["capture_fs"]:
                raise ValueError(f"wrong clock at cycle {i}: {when} {rise}")
            if fall is None:
                fall = int(negative)
            if not int(rise) < fall < period or int(negative) != fall:
                raise ValueError(f"inconsistent falling edge at {i}")
            compare("launch", sampled, state, i - 1)
        if i >= 6 and int(early):
            if not 0 < int(early) <= int(late) < period:
                raise ValueError(f"tile output changed on FIFO clock at {i}")
            changes.append((int(early), int(late)))
        previous = int(when)
        if not held or rst:
            state = advance(state)
        valid |= held
        tag = epoch << 14 | ordinal
        if int(data, 16) != tag << 64 | state:
            raise ValueError(f"wrong input or tag at {i}")
        workload.update(f"{rst}{valid}{ready}{data}\n".encode())
        can_accept = int(not rst and len(pending) < 5)
        launch = valid & can_accept
        present = int(not rst and bool(pending) and i >= pending[0][0] + 4)
        if flags != f"{rst}{valid}{can_accept}{launch}{present}{ready}":
            raise ValueError(f"unexpected handshake at {i}: {flags}")
        if i and int(reserved) != len(pending):
            raise ValueError(f"bad reservation count at {i}")
        if rst:
            dropped += len(pending)
            pending.clear()
            writes.clear()
            if i:
                epoch += 1
                ordinal = 0
        else:
            if i in writes:
                compare("write", result, writes.pop(i), i - 3)
            if present:
                k, expected_tag, value = pending[0]
                if int(payload, 16) >> 40 != expected_tag:
                    raise ValueError(f"wrong tag or epoch at {i} from {k}")
                compare("transfer" if ready else "stalled", payload[-10:], value, k)
                if ready:
                    pending.popleft()
                    latencies.append(i - k)
            if launch:
                value = reference("tiledcompact_wave", state)
                writes[i + 3] = value
                pending.append((i, tag, value))
                ordinal += 1
                accepted += 1
                peak = max(peak, len(pending))
        held = int(not rst and valid and not can_accept)
    delivered = len(latencies)
    if (pending or writes or peak != 5 or accepted != delivered + dropped or
            dropped != 7 or delivered != 20591 or latencies[:10000] != [4] * 10000):
        raise ValueError("stream length, capacity, reset or latency mismatch")
    cycles = i + 1 - 2
    return dict(mode=MODES[mode], cycles=cycles, accepted=accepted, delivered=delivered,
                discarded=dropped, peak=peak, latency_cycles_min=min(latencies),
                latency_cycles_max=max(latencies), latency_cycles_mean=sum(latencies) / delivered,
                transfers_per_second=None if first else delivered * 1e15 / (cycles * period),
                continuous_per_second=None if first else 1e15 / period,
                burst_per_second=None if first else (delivered - 10000) * 1e15 / ((cycles - 10004) * period),
                source_fall_fs=fall, first_change_fs=min(e for e, _ in changes),
                last_change_fs=max(l for _, l in changes), workload_sha256=workload.hexdigest(),
                mismatches=mismatch, first_failure=first, correct=not first)


def check(folder, logs):
    manifest = read(folder / "manifest.json")
    name = manifest["layout"]
    tile, periods = TILES[folder.name]
    if name != tile or read(folder / "cases.json") != [[t, p, 2] for t, p in zip(CORNERS, periods)]:
        raise ValueError("unexpected tile or cases")
    for filename, expected in manifest["sha256"].items():
        if digest(folder / filename) != expected or digest(logs / filename) != expected:
            raise ValueError(f"staged file differs: {filename}")
    if digest(logs / "manifest.json") != digest(folder / "manifest.json"):
        raise ValueError("stale manifest")
    results = {}
    fingerprints = set()
    for tag, spec in manifest["corners"].items():
        prefix = f"{tag}_{spec['period_ps']}"
        trace = logs / f"{prefix}_events.log"
        if not trace.is_file():
            raise ValueError(f"missing {trace.name}, inspect the compile and simulation logs")
        with trace.open() as lines:
            cases = [score(lines, n, spec) for n in range(3)]
            if lines.readline():
                raise ValueError(f"extra observations after {prefix}")
        results[tag] = cases
        for row in cases:
            fingerprints.add(row["workload_sha256"])
            print(prefix, row["mode"], row["mismatches"], row["delivered"], "transfers")
    if set(results) != set(CORNERS) or len(fingerprints) != 1:
        raise ValueError("incomplete corner set or unequal workloads")
    report = dict(layout=name, corners=results, manifest_sha256=digest(folder / "manifest.json"))
    (logs / "transactions.json").write_text(json.dumps(report, indent=2) + "\n")
    for tag, rows in results.items():
        for row in rows:
            expected = row["mode"] == "falling" or (row["mode"] == "matched" and name == "compact_cut15")
            if row["correct"] != expected or (not expected and not all(row["mismatches"].values())):
                raise ValueError(f"unexpected result at {tag} for {row['mode']}")
    return report


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    try:
        check(args.trial, args.logs)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
