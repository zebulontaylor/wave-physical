"""Characterize a dual-rail launch, pulse-assisted buffer and static receiver."""

from bisect import bisect_left
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing import sweep
from surfing.pulses.chain import spine

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
BUILD = sweep.BUILD / "io"


@dataclass(frozen=True)
class Corner:
    v: float
    temp: int
    period: int
    slew: int
    width: int
    step: float


CORNERS = {
    "tt": Corner(1.8, 25, 1000, 80, 180, 2.03),
    "ff": Corner(1.95, -40, 700, 55, 120, 1.37),
    "ss": Corner(1.4, -40, 3000, 250, 530, 6.07),
}
BITS = "01101001"
PERIOD_PCT = (25, 40, 45, 50, 55, 60, 70, 100)
# The compact simulation uses these nominal transmitter values and
# conservative receiver limits. Check them against the analog traces.
ENVELOPE = {
    "tt": dict(
        tx_delay_ps=69.5,
        tx_width_ps=175,
        min_width_ps=120,
        min_gap_ps=100,
        max_settle_ps=220,
        min_contamination_ps=100,
    ),
    "ff": dict(
        tx_delay_ps=42,
        tx_width_ps=116,
        min_width_ps=80,
        min_gap_ps=70,
        max_settle_ps=140,
        min_contamination_ps=60,
    ),
    "ss": dict(
        tx_delay_ps=211,
        tx_width_ps=595,
        min_width_ps=425,
        min_gap_ps=300,
        max_settle_ps=700,
        min_contamination_ps=350,
    ),
}
SOURCES = (
    "io/boundary.py",
    "io/io.spice",
    "and.spice",
    "models.sha256",
    "sweep.py",
    "pulses/chain.py",
    "pulses/chain.spice",
    "cells/dual.spice",
)


def simulate(corner, trial, body, nodes, end):
    """Return normalized traces and times in ps, keeping the SPICE deck and log."""
    c = CORNERS[corner]
    stem = f"{corner}_{trial}"
    deck, data, log = [BUILD / f"{stem}.{suffix}" for suffix in ("sp", "dat", "log")]
    data.unlink(missing_ok=True)
    signals = " ".join(f"v({node})" for node in nodes)
    deck.write_text(f"""Dual-rail boundary {stem}
.option scale=1u
.temp {c.temp}
.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0
.include "../models/lod.spice"
.include "../models/sky130_fd_pr__nfet_01v8__{corner}.corner.spice"
.include "../models/sky130_fd_pr__pfet_01v8__{corner}.corner.spice"
.include "../models/sky130_fd_pr__nfet_01v8__mismatch.corner.spice"
.include "../models/sky130_fd_pr__pfet_01v8__mismatch.corner.spice"
.include "../../../surfing/and.spice"
.include "../../../surfing/io/io.spice"
.include "../../../surfing/cells/dual.spice"
.include "../../../surfing/pulses/chain.spice"
Vdd vdd 0 {c.v}
{body}
.control
set num_threads=1
set wr_singlescale
set numdgt=11
tran {c.step}p {end}p 0 {c.step}p
wrdata {data.name} {signals}
quit
.endc
.end
""")
    subprocess.run(
        ["ngspice", "-n", "-b", deck.name, "-o", log.name],
        cwd=BUILD,
        check=True,
        stdout=subprocess.DEVNULL,
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
    )
    if any(s in log.read_text().lower() for s in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {log}")
    t, traces = [], {n: [] for n in nodes}
    with data.open() as stream:
        for line in stream:
            stamp, *values = map(float, line.split())
            if not math.isfinite(stamp) or not all(map(math.isfinite, values)):
                raise ValueError(f"invalid sample in {data}")
            t.append(stamp * 1e12)
            for trace, value in zip(traces.values(), values, strict=True):
                trace.append(value / c.v)
    if not t or abs(t[-1] - end) > 0.001:
        raise ValueError(f"truncated transient in {data}")
    return t, traces


def source(pin, initial, edges, v, slew=30):
    val = initial * v
    lines = [f"V{pin} {pin} 0 PWL(0 {val}"]
    prev = 0
    for t, bit in edges:
        if val == bit * v:
            continue
        if t - slew / 2 <= prev:
            raise ValueError(f"overlapping edges on {pin} at {t}")
        prev = t + slew / 2
        lines.append(f"+ {t - slew / 2}p {val} {prev}p {bit * v}")
        val = bit * v
    return "\n".join(lines) + ")"


def connected(corner, period):
    c = CORNERS[corner]
    roots = [c.period + i * period for i in range(len(BITS))]
    clear_at = roots[-1] + 2 * c.period
    clk = [(r + delta, b) for r in roots for delta, b in ((0, 1), (period / 2, 0))]
    d = [(r - period / 2, int(bit)) for r, bit in zip(roots, BITS)]
    body = "\n".join(
        [
            source("clk", 0, clk, c.v),
            source("d", 0, d, c.v),
            source("clear", 1, [(c.period / 3, 0), (clear_at, 1)], c.v),
            spine(6, short=True),
            """Xtx d f0 t f vdd surf_tx
Cf0load f0 0 12f
Xtbuf t f f1 rt rf vdd sbuf
Cf1load f1 0 15f
Cf2load f2 0 20f
Cf3load f3 0 20f
Cf4load f4 0 20f
Cf5load f5 0 20f
Ct t 0 6f
Cf f 0 6f
Crt rt 0 3f
Crf rf 0 3f
Xrx rt rf clear q vdd surf_rx
Cq q 0 6f""",
        ]
    )
    nodes = "clk d clear f0 f1 f2 f3 f4 f5 t f rt rf q xtbuf.gt xtbuf.gf xtbuf.xt.pre xtbuf.xf.pre".split()
    t, signals = simulate(corner, f"path_{period}", body, nodes, clear_at + c.period + 1)
    return t, signals, roots, clear_at


def edges(t, y, level=0.5):
    return [
        (t[i - 1] + (level - y[i - 1]) * (t[i] - t[i - 1]) / (y[i] - y[i - 1]), int(val >= level))
        for i, val in enumerate(y)
        if i and (val >= level) != (y[i - 1] >= level)
    ]


def interval(xs):
    xs = list(xs)
    return [round(min(xs), 3), round(max(xs), 3)]


def pulse_times(t, trace, count, name):
    transitions = edges(t, trace)
    if [b for _, b in transitions] != [1, 0] * count:
        raise ValueError(f"{name} count")
    pairs = []
    prev = 0
    for i in range(count):
        start, end = transitions[2 * i][0], transitions[2 * i + 1][0]
        lo, hi = bisect_left(t, start), bisect_left(t, end)
        if max(trace[lo:hi]) < 0.9:
            raise ValueError(f"{name} runt")
        if min(trace[prev:lo]) > 0.1:
            raise ValueError(f"{name} did not reset")
        pairs.append((start, end))
        prev = hi
    if min(trace[prev:]) > 0.1:
        raise ValueError(f"{name} did not reset")
    return pairs


def dual_times(t, signals, prefix, bits):
    events = []
    for pin, bit in (("t", "1"), ("f", "0")):
        name = prefix + pin
        pairs = pulse_times(t, signals[name], bits.count(bit), name)
        events.extend((a, b, bit) for a, b in pairs)
    events.sort()
    if "".join(b for _, _, b in events) != bits:
        raise ValueError(f"{prefix}rail order")
    if any(events[j - 1][1] >= events[j][0] for j in range(1, len(events))):
        raise ValueError(f"{prefix}rail overlap")
    return [(a, b) for a, b, _ in events]


def measure_changes(t, q, bits, arrivals):
    """Measure 10–90% transitions and reject any other threshold crossings."""
    expected = [
        (a, int(bit))
        for a, bit, old in zip(arrivals, bits, "0" + bits[:-1], strict=True)
        if bit != old
    ]
    if abs(q[0]) >= 0.1:
        raise ValueError("Q not cleared")
    transitions = [edges(t, q, level) for level in (0.1, 0.5, 0.9)]
    for trans in transitions:
        if [b for _, b in trans] != [b for _, b in expected]:
            raise ValueError("Q glitch or missing change")
    changes = []
    for j, (a, _) in enumerate(expected):
        x = sorted(tr[j][0] for tr in transitions)
        if x[0] < a:
            raise ValueError("Q changed before data")
        changes.append((x[0], x[-1]))
    return changes


def samples(t, q, markers):
    """Sample Q on each rising marker, flagging values outside the logic bands."""
    bits = []
    for stamp, _ in markers:
        i = bisect_left(t, stamp)
        value = q[i - 1] + (q[i] - q[i - 1]) * (stamp - t[i - 1]) / (t[i] - t[i - 1])
        bits.append("1" if value >= 0.9 else "0" if value <= 0.1 else "x")
    return "".join(bits)


def measure_path(t, signals, roots, clear):
    taps = [pulse_times(t, signals[f"f{j}"], len(BITS), f"f{j}") for j in range(6)]
    tx = dual_times(t, signals, "", BITS)
    rx = dual_times(t, signals, "r", BITS)
    arrivals = [a for a, _ in rx] + [clear]
    changes = iter(measure_changes(t, signals["q"], BITS + "0", arrivals))
    settle, contamination, latency, before, after, reset, quiet = [], [], [], [], [], [], []
    last = 0
    data_setup, data_hold = [], []
    updates = iter(edges(t, signals["d"]))
    for i, bit in enumerate(BITS):
        if not roots[i] < taps[0][i][0] < tx[i][0] < rx[i][0] < taps[5][i][0]:
            raise ValueError("causal order")
        launch = taps[0][i][0]
        if i:
            quiet.append(launch - taps[0][i - 1][1])
        if i and BITS[i - 1] != bit:
            update, value = next(updates)
            if value != int(bit):
                raise ValueError("incorrect d stimulus")
            data_setup.append(launch - update)
            data_hold.append(update - taps[0][i - 1][1])
            change, stable = next(changes)
            settle.append(stable - arrivals[i])
            contamination.append(change - arrivals[i])
            latency.append(stable - roots[i])
            after.append(change - last)
            before.append(taps[5][i][0] - stable)
        last = taps[5][i][0]
        # Before the next rail enters the gate both dynamic nodes and
        # their delayed resets must be high and both outputs low.
        end = tx[i + 1][0] if i + 1 < len(BITS) else clear
        lo, hi = bisect_left(t, rx[i][0]), bisect_left(t, end)
        invalid = [
            j
            for j in range(lo, hi)
            if max(signals["rt"][j], signals["rf"][j]) > 0.1
            or min(
                signals[name][j]
                for name in ("xtbuf.gt", "xtbuf.gf", "xtbuf.xt.pre", "xtbuf.xf.pre")
            )
            < 0.9
        ]
        if not invalid or invalid[-1] + 1 >= hi:
            raise ValueError("incomplete buffer recovery")
        reset.append(t[invalid[-1] + 1] - tx[i][0])
    clear_start, clear_end = next(changes)
    markers = {f"f{j}": samples(t, signals["q"], taps[j]) for j in range(2, 6)}
    if markers["f5"] != BITS or min(before + after) <= 0 or clear_start < last:
        raise ValueError("Q not valid at marker")
    return {
        "sampled_q": markers,
        "d_setup_ps": round(min(data_setup), 3),
        "d_hold_ps": round(min(data_hold), 3),
        "tx_delay_ps": interval(a - tap[0] for (a, _), tap in zip(tx, taps[0])),
        "tx_width_ps": interval([b - a for a, b in tx]),
        "tx_minus_fast_ps": interval([a - f[0] for (a, _), f in zip(tx, taps[1])]),
        "tx_low_ps": round(min(quiet), 3),
        "rx_width_ps": interval([b - a for a, b in rx]),
        "rx_gap_ps": round(min(rx[i][0] - rx[i - 1][1] for i in range(1, len(rx))), 3),
        "rx_settle_ps": interval(settle),
        "rx_contamination_ps": interval(contamination),
        "buffer_recovery_ps": interval(reset),
        "latency_ps": interval(latency),
        "valid_marker_ps": interval([a - r for (a, _), r in zip(taps[5], roots)]),
        "setup_ps": round(min(before), 3),
        "hold_ps": round(min(after), 3),
        "clear_ps": round(clear_end - clear, 3),
    }


def receiver(corner):
    """Alternate rails, testing each width and gap with a fresh idle clear."""
    c = CORNERS[corner]
    env = ENVELOPE[corner]
    width_min, gap_min = env["min_width_ps"], env["min_gap_ps"]
    pairs = [(round(f * width_min), gap_min) for f in (0.15, 0.3, 0.45, 0.6, 0.75, 0.9)]
    pairs += [
        (w, g)
        for g in (gap_min, gap_min * 2, c.period - c.width)
        for w in (width_min, c.width, c.width * 2)
    ]
    seq = "1010"
    slot = 6 * c.period
    clear, events = [], {"one": [], "zero": []}
    for j, (w, g) in enumerate(pairs):
        start = j * slot
        clear.extend([(start + c.period / 2, 0), (start + slot - c.period / 2, 1)])
        for i, bit in enumerate(seq):
            a = start + c.period + i * (w + g)
            events["one" if bit == "1" else "zero"].append((a, w))
    sources = []
    for pin, pulses in events.items():
        lines = [f"V{pin} {pin} 0 PWL(0 0"]
        for a, w in pulses:
            slew = min(w - 1, c.slew)
            left, right = a - slew / 2, a + w - slew / 2
            lines.append(f"+ {left}p 0 {left + slew}p {c.v} {right}p {c.v} {right + slew}p 0")
        sources.append("\n".join(lines) + ")")
    body = "\n".join(
        [*sources, source("clear", 1, clear, c.v), "Xrx one zero clear q vdd surf_rx", "Cq q 0 6f"]
    )
    t, sig = simulate(corner, "rx", body, ["q"], slot * len(pairs) + 1)
    results = []
    for j, (w, g) in enumerate(pairs):
        lo = bisect_left(t, j * slot + c.period / 2)
        hi = bisect_left(t, j * slot + slot - c.period / 2)
        arrivals = [j * slot + c.period + i * (w + g) for i in range(len(seq))]
        row = {"width_ps": w, "gap_ps": g}
        try:
            changes = measure_changes(t[lo:hi], sig["q"][lo:hi], seq, arrivals)
        except ValueError as exc:
            row["reject"] = str(exc)
        else:
            row["settle_ps"] = interval(b - r for (_, b), r in zip(changes, arrivals))
            row["contamination_ps"] = interval(a - r for (a, _), r in zip(changes, arrivals))
        results.append(row)
    return results


def path_row(corner, period, run):
    row = {"period_ps": period}
    try:
        row.update(measure_path(*run))
    except ValueError as exc:
        row["reject"] = str(exc)
        t, signals, _, _ = run
        row["rise_count"] = {
            n: sum(b for _, b in edges(t, signals[n]))
            for n in ("f0", "t", "f", "f1", "rt", "rf", "f5")
        }
    else:
        if min(row["d_setup_ps"], row["d_hold_ps"]) <= 0:
            row["reject"] = "d changed during launch"
        elif row["rx_width_ps"][0] < ENVELOPE[corner]["min_width_ps"]:
            row["reject"] = "short receiver pulse"
        elif row["rx_gap_ps"] < ENVELOPE[corner]["min_gap_ps"]:
            row["reject"] = "short receiver gap"
    return row


def summary(paths, receiver_rows):
    version = subprocess.check_output(["ngspice", "-v"], text=True)
    return {
        "revision": sweep.REV,
        "ngspice": next(line.split()[1] for line in version.splitlines() if "ngspice-" in line),
        "source_sha256": {p: sha256((SURF / p).read_bytes()).hexdigest() for p in SOURCES},
        "bits": BITS,
        "corners": {k: asdict(c) for k, c in CORNERS.items()},
        "envelope": ENVELOPE,
        "paths": paths,
        "receiver": receiver_rows,
    }


def check_limits(results):
    """Require the model bounds to cover the accepted connected and isolated trials."""
    for corner, env in ENVELOPE.items():
        paths = results["paths"][corner]
        if "reject" in paths[-1]:
            raise ValueError(f"{corner} nominal path rejected")
        for field in ("tx_width_ps", "tx_delay_ps"):
            if abs(sum(paths[-1][field]) / 2 - env[field]) > 2:
                raise ValueError(f"{corner} nominal {field} outside 2 ps tolerance")
        bounds = [(r["rx_settle_ps"], r["rx_contamination_ps"]) for r in paths if "reject" not in r]
        for row in results["receiver"][corner]:
            if row["width_ps"] < env["min_width_ps"] or row["gap_ps"] < env["min_gap_ps"]:
                continue
            if "reject" in row:
                raise ValueError(f"{corner} failed receiver trial inside limits")
            bounds.append((row["settle_ps"], row["contamination_ps"]))
        for settled, changed in bounds:
            if settled[1] > env["max_settle_ps"] or changed[0] < env["min_contamination_ps"]:
                raise ValueError(f"{corner} receiver delay outside model limits")


def main():
    sweep.fetch_models()
    BUILD.mkdir(parents=True, exist_ok=True)
    paths, receiver_rows = {}, {}
    for corner, c in CORNERS.items():
        paths[corner] = []
        for pct in PERIOD_PCT:
            period = c.period * pct // 100
            row = path_row(corner, period, connected(corner, period))
            paths[corner].append(row)
            print(corner, period, row.get("reject", "pass"), flush=True)
        receiver_rows[corner] = receiver(corner)
    dest = BUILD / "results.json"
    results = summary(paths, receiver_rows)
    dest.write_text(json.dumps(results, indent=2, allow_nan=False) + "\n")
    check_limits(results)
    print(dest)


if __name__ == "__main__":
    main()
