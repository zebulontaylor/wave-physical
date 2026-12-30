"""Compare existing TT warnings with reset samples on matching gate transitions."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from surfing.optimized.archive import design_for, demand
from surfing.optimized.centered import profile, transmit
from surfing.optimized.rates import dump
from surfing.native import digest, freeze, words
from surfing.model import validate

RATES = HERE.parent / "rates"
BASE = RATES / "tt400_d70"


def patterns(graph, stream):
    """Pack pin-order operand bits in the same order as the cell tables."""
    data = np.asarray(stream, dtype=np.uint64)
    bits = [((data >> i) & 1).astype(np.uint8) for i in graph["input_bits"]]
    patterns = {}
    for node in graph["nodes"]:
        value = np.zeros(len(data), dtype=np.uint8)
        for pin in node["args"]:
            value = 2*value + bits[pin]
        patterns[node["id"]] = value
        if node["op"] == "smaj":
            out = (value == 3) | (value >= 5)
        elif node["op"] == "sand":
            out = value == 3
        elif node["op"] == "sxor":
            out = (value == 1) | (value == 2)
        else:
            demand(node["op"] == "sbuf", "wrong graph")
            out = value
        bits.append(out)
    return patterns


class Triggers:
    """Recover each trigger by adding its recorded native phase to the gate's tap."""

    def __init__(self, graph, cells, timing, tx, stream):
        inputs = transmit(graph, timing, tx, stream)
        record = freeze(graph, cells, timing, inputs)
        self.phase = np.ctypeslib.as_array(record.data).reshape(-1, len(stream))
        self.port_count = len(graph["inputs"])
        self.pattern = patterns(graph, stream)
        self.taps = timing["pulses"]
        self.period = timing["period_ps"]
        self.extension = np.arange(1, len(stream)-len(self.taps)+1) * self.period

    def spacing(self, gate):
        t = self.phase[gate-self.port_count].copy()
        size = len(self.taps)
        t[:size] += [tap["rise_ps"][gate] for tap in self.taps]
        t[size:] += self.taps[-1]["rise_ps"][gate] + self.extension
        return np.diff(t)


def lookup(graph, cells):
    curves, loads = validate(graph, cells)
    driven = defaultdict(list)
    for gate in graph["nodes"]:
        for pin, arg in enumerate(gate["args"]):
            driven[arg].append((gate["op"], pin))
    for pin in graph["outputs"]:
        driven[pin].append(("rx", 0))
    nodes = {n["id"]:n for n in graph["nodes"]}
    guards, match = {}, {}
    for i, node in nodes.items():
        length = len(node["args"])
        guards[i] = np.array([curves[node["op"], format(p, f"0{length}b"), max(1, loads[i])]["recovery_ps"]
                              for p in range(2**length)])
        drivers = tuple((nodes[a]["op"] if a in nodes else "tx", loads[a]) for a in node["args"])
        match[i] = node["op"], drivers, tuple(sorted(driven[i]))
    return guards, match


def comparison(graph, cells, timing, tx, guards, probes):
    samples, errors, examples = [], [], []
    for case in probes:
        path = RATES / f"fanout_tt_tile_taper_wn1.15_{case['case']}.json"
        source = json.loads(path.read_bytes())
        demand(case["source_sha256"] == source["samples_sha256"], "stale source")
        train = Triggers(graph, cells, timing, tx, source["source"]["words"])
        rows = case["by_gate"]
        for index, gate in enumerate(case["gate_ids"]):
            spacing = train.spacing(gate)
            patterns = train.pattern[gate]
            for j, estimate in enumerate(spacing):
                key = gate, int(patterns[j]), int(patterns[j+1])
                guard = int(guards[gate][key[1]])
                k = index*len(spacing)+j
                measured = guard + rows["full_guard_margin_ps"][k]
                local = guard + rows["guard_margin_ps"][k]
                spare = rows["ready_to_trigger_ps"][k]
                elapsed = None if spare is None else round(local-spare,3)
                samples.append((key, elapsed))
                errors.append(estimate-measured)
                if ((gate, j) == (512, 0) or
                        (gate, j) == (1664, 3) and "directed_indices" not in source or
                        gate in (1710, 1779) and j == 3 and "directed_indices" in source):
                    examples.append(dict(case=case["case"], gate=gate, launch=j+1,
                                         table_ps=guard, fitted_spacing_ps=round(float(estimate),3),
                                         full_spacing_ps=round(measured,3), local_spacing_ps=round(local,3),
                                         elapsed_ps=elapsed, ready_to_trigger_ps=spare,
                                         window_ps=rows["ready_window_ps"][k]))
    # This padding describes the samples we saw. It is not a statistical bound.
    error = float(max(abs(x) for x in errors))
    crossing = max(row["worst_crossing"]["error_ps"] for row in probes)
    pad = ceil(error + 2*crossing + 5 + 1)
    return samples, dict(measurements=len(errors), spacing_error_abs_ps=round(error,3),
                         replay_edge_error_ps=crossing, padding_ps=pad, examples=examples)


def compare(samples, match, guards, train, graph, pad):
    limits = {}
    for (gate, prev, nxt), elapsed in samples:
        key = match[gate], prev, nxt
        old = limits.get(key, 0)
        limits[key] = None if old is None or elapsed is None else max(elapsed, old)
    labels = ("unobserved", "reset_incomplete", "at_or_below_observation", "within_padding",
              "above_padding")
    groups = Counter(dict.fromkeys(labels, 0))
    no_sample = Counter()
    worst = None
    uncovered = None
    minimum = None
    for node in graph["nodes"]:
        gate = node["id"]
        pattern = train.pattern[gate]
        spacing = train.spacing(gate)
        margins = spacing - guards[gate][pattern[:-1]]
        warnings = margins < 0
        k = int(np.argmin(margins))
        if minimum is None or margins[k] < minimum["margin_ps"]:
            minimum = dict(gate=gate, launch=k+1, margin_ps=float(margins[k]),
                           fitted_spacing_ps=round(float(spacing[k]),3))
        codes = 8*pattern[:-1] + pattern[1:]
        for code in np.unique(codes[warnings]):
            prev, nxt = divmod(int(code), 8)
            key = match[gate], prev, nxt
            where = np.flatnonzero(warnings & (codes == code))
            times = spacing[where]
            if key not in limits:
                groups["unobserved"] += len(times)
                no_sample[node["op"]] += len(times)
                k = int(np.argmin(times))
                margin = float(times[k] - guards[gate][prev])
                if uncovered is None or margin < uncovered["margin_ps"]:
                    uncovered = dict(gate=gate, op=node["op"], launch=int(where[k])+1,
                                     margin_ps=margin, fitted_spacing_ps=round(float(times[k]),3))
            elif limits[key] is None:
                groups["reset_incomplete"] += len(times)
            else:
                margin = times-limits[key]
                groups["at_or_below_observation"] += int(np.sum(margin <= 0))
                groups["within_padding"] += int(np.sum((margin > 0) & (margin <= pad)))
                groups["above_padding"] += int(np.sum(margin > pad))
                k = int(np.argmin(margin))
                if worst is None or margin[k] < worst["margin_ps"]:
                    worst = dict(gate=gate, launch=int(where[k])+1, margin_ps=float(margin[k]),
                                 max_elapsed_ps=limits[key], fitted_spacing_ps=round(float(times[k]),3))
    for event in (uncovered, worst, minimum):
        if event is not None:
            event["margin_ps"] = round(event["margin_ps"],3)
    return dict(warnings=sum(groups.values()), classes=groups, smallest_table_margin=minimum,
                smallest_observed_margin=worst,
                unobserved_by_cell=no_sample, smallest_unobserved_margin=uncovered)


def compute():
    name = "fanout_tt_tile_taper_wn1.15_400ps_d70.json"
    trace = json.loads((HERE.parent / "traces" / name).read_bytes())
    design = design_for(trace)
    graph = design["graph"]
    archive = json.loads((BASE / "replay.json").read_bytes())
    cells = json.loads((HERE.parents[1] / "fitted/tt.json").read_bytes())
    tx, timing = profile(design, trace, json.loads((BASE / "leaves.json").read_bytes()))
    demand(archive["cells_sha256"] == digest(cells) and archive["tx_sha256"] == digest(tx)
           and archive["timing_sha256"] == digest(timing), "fitted inputs changed")
    probes = (HERE / "cones.json").read_bytes()
    guards, peers = lookup(graph, cells)
    samples, comparison_stats = comparison(graph, cells, timing, tx, guards, json.loads(probes))
    train = Triggers(graph, cells, timing, tx, words(graph, 10240))
    result = dict(cones_sha256=sha256(probes).hexdigest(),
                  replay_sha256=sha256((BASE / "replay.json").read_bytes()).hexdigest(),
                  comparison=comparison_stats)
    identities = {gate:gate for gate in peers}
    for name, match in (("same_gate", identities), ("same_neighbors", peers)):
        row = compare(samples, match, guards, train, graph, comparison_stats["padding_ps"])
        replay = archive["random_and_directed"]
        demand(row["warnings"] == replay["errors"]["recovery"],
               "failed to reproduce warning population")
        event = row["smallest_table_margin"]
        demand((event["gate"], event["launch"], event["margin_ps"]) ==
               (replay["limiting"]["recovery"]["node"], replay["limiting"]["recovery"]["launch"],
                round(replay["margins_ps"]["recovery"],3)), "wrong limiting trigger")
        result[name] = row
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    report = compute()
    path = HERE / "screening.json"
    if args.capture:
        dump(path, report)
    else:
        demand(report == json.loads(path.read_bytes()), "recovery screening changed")
    print(json.dumps(report, indent=2))
