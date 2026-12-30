"""Check the receiver, local clock pulses and captured words against the same launch IDs."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import replay
from surfing.reference import hd
from surfing.reference.measure import band
from surfing.sync.check import check_changes, slews, transitions
from surfing.tile import run, trace
from surfing.tile.measure import span

VDD = 1.8
OUTPUT_PS = 400


def budgets(kind):
    table = json.loads((run.SURF / "sync/limits.json").read_text())
    limits = table["tt" if kind == "one" else "tt_tree"]
    # Four whole period errors to cover the 3T to 4T sample, three to
    # cover the interval from the next launch to that same sample.
    return dict(
        setup=limits["setup_rising"] + 20 + 4 * 6,
        hold=limits["hold_rising"] + 20 + 3 * 6,
        high=limits["min_high"] + 26,
        low=limits["min_low"] + 26,
        clock_slew=limits["max_clock_slew_ps"],
        data_slew=limits["max_data_slew_ps"],
    )


def margins(budget, measured):
    for key in budget:
        a, b = measured[key]
        if not 0 < a <= b or ("slew" in key and a < 10):
            raise ValueError(f"bad {key} range")
    return {
        k: round((v - measured[k][1]) if "slew" in k else (measured[k][0] - v), 3)
        for k, v in budget.items()
    }


def price(kind):
    sizes = json.loads((run.SURF / "area/hd.json").read_text())
    config = replay.CASES[kind]
    area = sizes["width_um"] * sizes["height_um"]
    flops = 40 * config["banks"]
    counts = {"dfxtp_1": flops, config["cell"]: flops // config["fanout"]}
    total = sum(sizes["cells"][cell]["sites"] * area * n for cell, n in counts.items())
    return dict(cells=counts, area_um2=round(total, 4))


def summary(stream, kind, phase, measured):
    budget = budgets(kind)
    config = replay.CASES[kind]
    words = [run.graph.reference("tile", w) for w in stream["source"]["words"]]
    totals = defaultdict(list)
    for i, (row, word) in enumerate(zip(measured["capture"], words, strict=True)):
        if (
            row["index"] != i
            or row["bank"] != i % config["banks"]
            or row["bits"] != 40
            or row["word"] != word
            or row["settle_ps"] > OUTPUT_PS
            or row["settle_ps"] < 0
        ):
            raise ValueError(f"wrong capture at launch {i}")
        if not 0 < row["setup_ps"] or not 0 < row["hold_ps"]:
            raise ValueError("unstable D pin")
        for k in ("setup", "hold", "settle"):
            totals[k].append(row[k + "_ps"])
        totals["offset"] += row["offset_ps"]
    if not (3 * replay.PERIOD < min(totals["offset"]) <= max(totals["offset"]) < 4 * replay.PERIOD):
        raise ValueError("unexpected capture phase")
    for k in ("high", "low", "clock_slew", "data_slew"):
        totals[k].extend(measured[k + "_ps"])
    bounds = {k: span(v) for k, v in totals.items()}
    slack = margins(budget, bounds)
    if measured["clock_edges"] != len(words) * 40 // config["fanout"]:
        raise ValueError("wrong number of clock edges")
    if measured["rail_edges"] != len(words) * 40:
        raise ValueError("wrong number of rail pulses")
    return dict(
        source_phase_ps=phase,
        measured_ps=bounds,
        budget_ps=budget,
        margin_ps=slack,
        passed=min(slack.values()) >= 0,
        **price(kind),
    )


def observe(stream, kind, phase, time, signals):
    config = replay.CASES[kind]
    banks, fanout = config["banks"], config["fanout"]
    roots = replay.roots(stream)
    expected = [run.graph.reference("tile", w) for w in stream["source"]["words"]]
    rows = [
        dict(
            index=i,
            bank=i % banks,
            word=0,
            bits=0,
            settle_ps=0,
            offset_ps=[],
            setup_ps=time[-1],
            hold_ps=time[-1],
        )
        for i in range(len(roots))
    ]
    half = {pin: trace.edges(time, v, VDD / 2) for pin, v in signals.items()}
    clocks, high, low, clock_slew, data_slew = {}, [], [], [], []
    for bank in range(banks):
        rising = [r + phase for r in roots[bank::banks]]
        src = half[f"src{bank}"]
        lead, trail = ("fall_ps", "rise_ps") if banks == 1 else ("rise_ps", "fall_ps")
        if src[lead] != rising or src[trail] != [r + config["width_ps"] for r in rising]:
            raise ValueError("mismatched clock source")
        for leaf in range(40 // fanout):
            pin = f"clk{bank}_{leaf}"
            edges = half[pin]
            actual = clocks[pin] = edges["rise_ps"]
            if not all(0 < a - b < replay.PERIOD for a, b in zip(actual, rising, strict=True)):
                raise ValueError(f"wrong pulse on {pin}")
            for level in (0.1, 0.9):
                full = trace.edges(time, signals[pin], level * VDD)
                if [bit for _, bit in transitions(full)] != [1, 0] * len(rising):
                    raise ValueError(f"runt or glitch on {pin}")
            high.extend(trace.widths(edges))
            low.extend(b - a for a, b in zip(edges["fall_ps"][:-1], actual[1:], strict=True))
            clock_slew.extend(slews(time, signals[pin], VDD))

    widths, cq, intervals = [], [], []
    for bit, pair in enumerate(stream["outputs"]):
        events = trace.events(pair, half)
        levels = [word >> bit & 1 for word in expected]
        if [e[2] for e in events] != levels:
            raise ValueError(f"wrong rail at bit {bit}")
        widths.extend(e[1] for e in events)
        d = f"d{bit}"
        data_slew.extend(slews(time, signals[d], VDD))
        starts = [e[0] for e in events]
        samples = [clocks[f"clk{j%banks}_{bit//fanout}"][j // banks] for j in range(len(roots))]
        if transitions(half[d]) and transitions(half[d])[0][0] <= starts[0]:
            raise ValueError(f"latch {bit} changed before data")
        if signals[d][0] > 0.1 * VDD or levels[0] != 0:
            raise ValueError("bad clear")
        check_changes(d, half[d], levels, starts, samples)
        for bank in range(banks):
            q = f"q{bank}_{bit}"
            active = samples[bank::banks]
            cq.extend(
                check_changes(q, half[q], levels[bank::banks], active, [t + OUTPUT_PS for t in active])
            )
        for j, (clock, want) in enumerate(zip(samples, levels, strict=True)):
            q = f"q{j%banks}_{bit}"
            value, start, end = band(time, signals[d], clock, VDD)
            actual, settle, until = band(time, signals[q], clock + OUTPUT_PS, VDD)
            if actual != want or value != want:
                raise ValueError(f"launch {j}, bit {bit}: D={value} Q={actual} expected {want}")
            intervals.append((start - roots[j], end - roots[j]))
            row = rows[j]
            row["bits"] += 1
            row["word"] |= actual << bit
            row["setup_ps"] = round(min(row["setup_ps"], clock - start), 3)
            row["hold_ps"] = round(min(row["hold_ps"], end - clock), 3)
            row["settle_ps"] = round(max(row["settle_ps"], settle - clock), 3)
            row["offset_ps"].append(clock - roots[j])
    for row in rows:
        row["offset_ps"] = span(row["offset_ps"])
    return dict(
        capture=rows,
        clock_edges=sum(map(len, clocks.values())),
        rail_edges=len(widths),
        high_ps=span(high),
        low_ps=span(low),
        clock_slew_ps=span(clock_slew),
        data_slew_ps=span(data_slew),
        cq_ps=span(cq),
        rail_width_ps=span(widths),
        common_ps=[round(max(a for a, b in intervals), 3), round(min(b for a, b in intervals), 3)],
    )


def measure(stream, data, kind, phase, work):
    text = (work / "run.log").read_text()
    if any(s in text.lower() for s in ("warning", "error", "aborted")):
        raise ValueError("ngspice reported a diagnostic")
    (simulator,) = re.findall(r"^(ngspice-\S+) done$", text, re.M)
    if replay.deck(stream, kind, phase) != (work / "run.sp").read_text():
        raise ValueError("different circuit")
    tracefile = work / "trace.raw"
    time, signals = trace.read_raw(tracefile, stream["source"]["stop_ps"])
    values = observe(stream, kind, phase, time, signals)
    hashes = {p.name: hd.digest(p) for p in sorted(work.glob("*.spice"))}
    return dict(
        simulator=simulator,
        inputs=replay.check_source(stream, data),
        deck_sha256=hd.digest(work / "run.sp"),
        samples_sha256=trace.payload_sha256(tracefile),
        includes_sha256=hashes,
        kind=kind,
        step_ps=replay.STEP,
        measured=values,
        summary=summary(stream, kind, phase, values),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=replay.CASES)
    parser.add_argument("phase", type=int)
    parser.add_argument("work", type=Path)
    parser.add_argument("--input", type=Path, default=replay.HERE / "fanout.json")
    args = parser.parse_args()
    stream = json.loads(args.input.read_bytes())
    data = json.loads(replay.TT.read_bytes())
    result = measure(stream, data, args.kind, args.phase, args.work)
    (args.work / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps(result["summary"], indent=2))
    raise SystemExit(int(not result["summary"]["passed"]))
