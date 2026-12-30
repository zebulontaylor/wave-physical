#!/usr/bin/env python3
"""Save the measured overlap and storage checks for a connected alternative."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.optimized.run import HERE, circuit, graph_hash
from surfing.optimized.failure import diagnose
from surfing.tile.measure import Reject, measure
from surfing.tile.trace import events
from graph import reference

SURF = HERE.parent


def demand(condition, detail):
    if not condition:
        raise ValueError(detail)


def design_for(r):
    if "directed_indices" in r:
        from surfing.optimized import stress
        demand(r["directed_indices"] == list(stress.INDICES), "wrong stress operand selection")
        return stress.circuit()
    d = circuit(r["name"], r["variant"], r["timing"]["corner"], taper=r["taper"],
                keeper="keeper.spice" in r["includes_sha256"], wn=r["spine_wn_um"],
                period=r["source"]["period_ps"], step=r["step_ps"], assist=r["assist"])
    if "data_offset_ps" in r:
        from surfing.compact.design import drive
        return drive(d, r["data_offset_ps"])
    return d


def capture(dest):
    """Re-read every analog sample and compare with the run's saved measurements."""
    path, = [p for p in (dest / "results.json", dest / "failure.json") if p.is_file()]
    original = json.loads(path.read_text())
    d = design_for(original)
    try:
        report = measure(d, dest)
    except Reject as err:
        report = err.report
    report.update(variant=original["variant"], taper=original["taper"],
                  graph_sha256=graph_hash(d["graph"]))
    demand(report == original, "saved data differs from the raw trace")
    return compact(report, d, dest)


def compact(report, d, dest):
    """Condense a complete transient after the full edge checks have passed."""
    edges = report.pop("edges")
    report.pop("pins")
    report["root_ps"] = edges["clk"]["rise_ps"]
    if "failure" in report:
        report["diagnostic"] = diagnose(d, dest, cycles=report.get("capture_cycles", 2),
                                        shift=report.get("capture_shift_ps", 0))
        report["failed_edges"] = {k: edges[k] for k in report["failure"]["nodes"]}
    else:
        # All physical transmitter pairs must represent the corresponding
        # bit, even when multiple pairs share a single launch pin.
        bits = d["graph"].get("input_bits", d["graph"]["inputs"])
        arrivals = [[] for _ in report["source"]["words"]]
        for bit, pair in zip(bits, d["pins"]["inputs"], strict=True):
            pulses = events(pair, edges)
            demand([v for _, _, v in pulses] == [(w >> bit) & 1 for w in report["source"]["words"]],
                   "transmitter alias mismatch")
            for launch, pulse in zip(arrivals, pulses, strict=True):
                launch.append(pulse[0])
        report["tx_rises_ps"] = [[min(t), max(t)] for t in arrivals]
        report["result_rises_ps"] = [[min(row["rise_ps"]), max(row["rise_ps"])]
                                     for row in report["outputs"]]
        report.pop("inputs")
        report.pop("outputs")
        report["timing"].pop("pulses")
        report["q_edges"] = [edges[k] for k in d["pins"]["q"]]
    audit(report)
    return report


def audit(r):
    d = design_for(r)
    demand(sha256(d["deck"].encode()).hexdigest() == r["deck_sha256"], "different SPICE deck")
    demand(graph_hash(d["graph"]) == r["graph_sha256"], "different physical graph")
    for lib in d["libs"]:
        h = sha256((SURF / lib).read_bytes()).hexdigest()
        demand(h == r["includes_sha256"][Path(lib).name], f"different {lib}")
    demand(re.fullmatch("[0-9a-f]{64}", r["samples_sha256"]), "bad trace digest")
    words = d["source"]["words"]
    period = d["source"]["period_ps"]
    read_delay = period*r.get("capture_cycles", 2) + r.get("capture_shift_ps", 0)
    roots = [d["source"]["rise_ps"] + j*period for j in range(len(words))]
    demand(r["source"] == d["source"] and r["root_ps"] == roots, "wrong input sequence")
    if "failure" in r:
        demand(set(r["failed_edges"]) == set(r["failure"]["nodes"]), "missing failing pins")
        for j, row in enumerate(r["diagnostic"]["reads"]):
            demand(row["time_ps"] == roots[j] + read_delay and
                   row["expected"] == reference(r["name"], words[j]), "wrong reference sample")
        return
    demand(r["timing"]["period_ps"] == period, "wrong clock period")
    demand([l["count"] for l in r["levels"]] == list(map(len, d["pins"]["leaves"])),
           "incomplete pulse bank")
    for stage in r["levels"]:
        demand(min(stage["min_data_peak_v"], stage["min_fast_peak_v"]) >= .9*d["supply_v"],
               "runt pulse")
        demand(stage["min_low_gap_ps"] > 0 and stage["max_inactive_v"] < .5*d["supply_v"],
               "input rails overlap")
    demand(len(r["q_edges"]) == len(d["pins"]["q"]), "missing receivers")
    for row, word, root in zip(r["q"], words, roots, strict=True):
        low, high = row["stable_ps"]
        sample = root + read_delay
        demand(low < sample < high and row["time_ps"] == sample, "invalid sample point")
        expected = reference(r["name"], word)
        actual = 0
        for bit, trace in enumerate(r["q_edges"]):
            state = sum(t < sample for t in trace["rise_ps"]) - sum(t < sample for t in trace["fall_ps"])
            demand(state in (0, 1), "invalid Q edge count")
            actual |= state << bit
        demand(actual == expected == row["word"], "wrong receiver value")
    demand(len(r["tx_rises_ps"]) == len(r["result_rises_ps"]) == len(words), "lost launch")
    for j, overlap in zip(range(1, len(words)), r["overlap"], strict=True):
        demand(overlap["new_launch"] == j, "wrong overlapping launch")
        low, high = overlap["input_span_ps"]
        demand([low, high] == r["tx_rises_ps"][j], "incomplete input span")
        lead = round(r["result_rises_ps"][j-1][0] - high, 3)
        demand(lead == overlap["before_first_old_output_ps"], "wrong launch separation")
        last = round(r["result_rises_ps"][j-1][1] - high, 3)
        demand(last == overlap["before_last_old_output_ps"], "wrong last output separation")
        if overlap["old_gates_high"]:
            pulse = overlap["witness"]
            demand(pulse["rise_ps"] < low <= high < pulse["fall_ps"], "missing overlap witness")


def save(dest):
    data = capture(dest)
    path = HERE / f"{data['variant']}_{data['timing']['corner']}_{dest.name}.json"
    if data["variant"] == "fanout" and data["name"] == "tile":
        # The independent tile checker replays all 256 transmitter pairs,
        # the four spines and every receiver from the original edge lists.
        source = dest / ("failure.json" if "failure" in data else "results.json")
        full = json.loads(source.read_text())
        trace = HERE / "traces" / path.name
        trace.parent.mkdir(exist_ok=True)
        trace.write_text(json.dumps(full, separators=(",", ":"), allow_nan=False) + "\n")
        data["trace_sha256"] = sha256(trace.read_bytes()).hexdigest()
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    return path


def verify_saved(path):
    data = json.loads(path.read_text())
    audit(data)
    if data["variant"] == "fanout" and data["name"] == "tile":
        trace = (HERE / "traces" / path.name).read_bytes()
        demand(sha256(trace).hexdigest() == data["trace_sha256"], "different edge lists")
        full = json.loads(trace)
        for field in ("deck_sha256", "graph_sha256", "samples_sha256", "source",
                      "failure", "q", "overlap", "levels", "assessment",
                      "capture_cycles", "capture_shift_ps", "read_trials",
                      "tx_timing", "three_words", "data_offset_ps", "tx_low", "input_margins",
                      "directed_indices"):
            demand(full.get(field) == data.get(field), f"different {field} in trace")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, help="run directory containing trace.raw")
    args = parser.parse_args()
    if args.capture:
        print(save(args.capture))
    else:
        for path in sorted([*HERE.glob("*.json"), *HERE.glob("rates/fanout_*.json")]):
            verify_saved(path)
            print(f"PASS {path.name}")
