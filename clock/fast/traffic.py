"""Reconstruct free-running clock edges, valid tokens and reads from a CAE run."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "closedloop"))
from check_run import check, events, pins
from raw import bench
from prepare import CONTROLLER, digest


def schedule(cal, insertion):
    """Return all expected RAW rows and the (epoch, word) read times in fs."""
    period = 1000 * cal["period_ps"]
    half = period // 2
    ref = 1000 * cal["reference_ps"]
    if not 0 < insertion < period or insertion == half:
        raise ValueError("the consumer needs a distinct local edge within the same raw cycle")
    raw = [(ref//2, "1", "1", "x", "x", "x")]
    raw += [(i*ref//2, str(i % 2), "1", "0", "1", "0") for i in (2, 3, 4)]
    first, drain, restart = (cal[k+"_fs"] for k in ("first_source", "drained", "restart"))
    # Finish on the first falling edge after the fourth local restart read.
    stop = restart + (7 if insertion < half else 8)*period
    for start, end in ((cal["lock_fs"], cal["stop_fs"]), (cal["next_lock_fs"], stop)):
        for t in range(start+half, end, period):
            for phase in range(2):
                # After the NBA update the falling edge sees the next token.
                edge = t + phase*period
                enabled = first <= edge <= drain-3*period or edge >= restart
                idle = edge <= first or drain < edge <= restart
                valid = first+3*period <= edge <= drain or edge >= restart+3*period
                raw.append((t+phase*half, str(1-phase), "0", str(int(enabled)),
                            str(int(idle)), str(int(valid))))
    reads = [(t+insertion, 1, i) for i,t in enumerate(range(first+3*period, drain+1, period))]
    reads += [(restart+(i+3)*period+insertion, 2, i) for i in range(4)]
    return raw, reads


def reload_time(cal, trace):
    (t,), = trace["RELOAD"]
    ref = 1000*cal["reference_ps"]
    if not (ref <= t-cal["unlock_fs"] <= 2*ref and t < cal["next_request_fs"]):
        raise ValueError("restart data changed outside the idle interval")
    return t


def validate(cal, insertion, expected, trace, changes, bits):
    raw, reads = schedule(cal, insertion)
    if trace["RAW"] != raw:
        raise ValueError("incorrect raw edge, launch enable, drain or valid")
    if len(trace["READ"]) != len(reads):
        raise ValueError("incorrect local read count")
    value, known, j = 0, 0, 0
    times = [r[0] for r in changes]
    before, after = [], []
    for (t, epoch, i), record in zip(reads, trace["READ"], strict=True):
        while j < len(changes) and changes[j][0] < t:
            _, pin, level = changes[j]
            bit = int(pin)
            if not 0 <= bit < bits:
                raise ValueError(f"invalid output bit {bit}")
            known &= ~(1 << bit)
            if level in ("0", "1"):
                known |= 1 << bit
                value = (value & ~(1 << bit)) | (int(level) << bit)
            j += 1
        want = expected[min(i, len(expected)-1)]
        if (known != (1 << bits)-1 or want != value or record[:3] != (t, str(epoch), str(i))
                or int(record[3], 16) != value):
            raise ValueError(f"invalid epoch {epoch} read {i} or Q at {t} fs")
        before.append(t-times[j-1])
        if j < len(times):
            after.append(times[j]-t)
    if min(after) <= 0:
        raise ValueError("Q changed on the local read edge")
    first = cal["first_source_fs"]
    return dict(raw_rises=len(raw)//2, reload_fs=reload_time(cal, trace),
                warmup_rises=sum(r[0] < first for r in raw[4::2]),
                checked_words=len(expected), held_reads=len(reads)-len(expected)-4, restart_reads=4,
                insertion_fs=insertion, min_stable_before_fs=min(before), min_stable_after_fs=min(after))


def audit(logs):
    cases = check(logs, logs)
    if cases != pins.read(logs / "pin_checks.json") or not all(c["passed"] for c in cases.values()):
        raise ValueError("closed-loop pin checks changed or failed")
    manifest = pins.read(logs / "manifest.json")
    name = (logs / "inputs.sha256").read_text().split()[1].split("/")[-2]
    source = bench(name, manifest, pins.read(logs / "table.json"))
    if ((logs / "gate_tb.sv").read_text() != source or digest(logs / "controller.sv") != digest(CONTROLLER)):
        raise ValueError("unexpected raw-clock testbench or controller")
    results = {}
    for tag, case in cases.items():
        cal = case["calibration"]
        trace = events(logs / f"{tag}_calibration.log")
        changes = events(logs / f"{tag}_q.log")["Q"]
        _, expected = pins.stimulus(logs / f"{tag}_stimulus.log", case["top"], case["words"],
                                    cal["period_ps"]*1000)
        skew = case["pins"][manifest["captures"][0]+"/D"]["insertion_fs"]
        results[tag] = validate(cal, skew, expected, trace, changes, len(manifest["captures"]))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, help="CAE directory printed by scripts/cae.sh")
    print(json.dumps(audit(parser.parse_args().logs), indent=2))
