"""Replay the shifted tile with every gate's measured timing leaf and both TX rails."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2] / "wave-eda")]
from surfing.native import digest, replay, words
from surfing.native.archive import summarize
from surfing.native.transitions import transition
from surfing.optimized.archive import demand, design_for, verify_saved
from surfing.optimized.rates import CENTERED, dump
from surfing.optimized.run import BUILD, graph_hash
from surfing.tile.trace import edges, events, payload_sha256, read_raw, widths

def leaves(d, trace, raw):
    """Retain every logic leaf. The TX pins already have their own archive."""
    demand(payload_sha256(raw) == trace["samples_sha256"], "wrong raw transient")
    time, signals = read_raw(raw, d["source"]["stop_ps"])
    rows = []
    for node in d["graph"]["nodes"]:
        e = edges(time, signals[f"f{node['id']}"], d["supply_v"]/2)
        demand(len(e["rise_ps"]) == len(trace["q"]), "missing local clock")
        rows.append([e["rise_ps"], widths(e)])
    return rows


def profile(d, trace, gates):
    g = d["graph"]
    rows = []
    tx = trace["tx_timing"]
    for i, pair in enumerate(d["pins"]["inputs"]):
        pin = tx[f"f{4*(i//4)}"]
        rises = pin["rise_ps"]
        seq = events(pair, trace["edges"])
        demand(len(rises) == len(seq) == 6, "missing transmitter launch")
        values = []
        for bit in range(2):
            group = [(t - root, w) for root, (t, w, b) in zip(rises, seq, strict=True) if b == bit]
            demand(group, "both polarities are required")
            values.append([fmean(xs) for xs in zip(*group)])
        rows.append(values)
    taps = [[tx[f"f{4*(i//4)}"]["rise_ps"], widths(tx[f"f{4*(i//4)}"])]
            for i in g["inputs"]] + gates
    pulses = [dict(rise_ps=[r[j] for r, w in taps], width_ps=[w[j] for r, w in taps])
              for j in range(6)]
    return rows, dict(period_ps=d["source"]["period_ps"], corner=d["corner"],
                      pulses=pulses, per_node=True)


def transmit(graph, timing, tx, stream):
    period = timing["period_ps"]
    pulses = timing["pulses"]
    inputs = []
    for j, word in enumerate(stream):
        phase = min(j, len(pulses)-1)
        starts = pulses[phase]["rise_ps"]
        rises, widths_ps = [], []
        for i, pin in enumerate(graph["input_bits"]):
            delay, width = tx[i][(word >> pin) & 1]
            rises.append(starts[i] + (j-phase)*period + delay)
            widths_ps.append(width)
        inputs.append(dict(word=word, rise_ps=rises, width_ps=widths_ps))
    return inputs


def burst(graph, cells, timing, tx, receiver, stream):
    inputs = transmit(graph, timing, tx, stream)
    result = summarize(replay(graph, cells, timing, inputs, receiver=receiver, trace=True))
    outputs = result.pop("outputs")
    for key in ("sampled_ids", "rails", "inputs", "timing", "observed", "valid", "expected"):
        result.pop(key)
    if result["passed"]:
        for older in (1, 2):
            lead = [min(outputs[i-older]["rise_ps"]) - max(inputs[i]["rise_ps"])
                    for i in range(older, len(stream))]
            result[f"lead_{older}"] = dict(boundaries=len(lead), positive=sum(x > 0 for x in lead),
                                          minimum_ps=round(min(lead), 3),
                                          launch=lead.index(min(lead))+older)
    return result


def evaluate(trace, gates):
    d = design_for(trace)
    g = d["graph"]
    tx, timing = profile(d, trace, gates)
    receiver = json.loads((HERE.parent / "io/results.json").read_bytes())["envelope"]["tt"]
    for key in ("tx_delay_ps", "tx_width_ps"):
        receiver.pop(key)
    receiver["capture_ps"] = trace["q"][0]["time_ps"]
    cells = json.loads((HERE.parent / "fitted/tt.json").read_bytes())
    streams = transition().burst("tile")
    return dict(samples_sha256=trace["samples_sha256"], graph_sha256=graph_hash(g),
                cells_sha256=digest(cells), timing_sha256=digest(timing), tx_sha256=digest(tx),
                coverage=transition().summarize(g, streams),
                random_and_directed=burst(g, cells, timing, tx, receiver, words(g, 10240)),
                adjacent_pairs=burst(g, cells, timing, tx, receiver, streams))


def main(capture, period):
    offset, cycles, shift = CENTERED[period]
    name = f"fanout_tt_tile_taper_wn1.15_{period}ps_d{offset}.json"
    out = HERE / "rates" / f"tt{period}_d{offset}"
    verify_saved(HERE / "rates" / name)
    trace = json.loads((HERE / "traces" / name).read_bytes())
    demand((trace["capture_cycles"], trace["capture_shift_ps"]) == (cycles, shift),
           "wrong read phase")
    leaf_path, result_path = out / "leaves.json", out / "replay.json"
    if capture:
        raw = BUILD / "rates/tt" / f"{period}ps_d{offset}/trace.raw"
        dump(leaf_path, leaves(design_for(trace), trace, raw), small=True)
    result = evaluate(trace, json.loads(leaf_path.read_bytes()))
    result["leaves_sha256"] = sha256(leaf_path.read_bytes()).hexdigest()
    if capture:
        dump(result_path, result)
    elif result != json.loads(result_path.read_bytes()):
        raise ValueError("replay changed")
    for key in ("random_and_directed", "adjacent_pairs"):
        if not result[key]["passed"]:
            raise SystemExit(f"rejected {key}: {result[key]['first_failure']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true")
    parser.add_argument("--period", choices=tuple(CENTERED), type=int, default=460)
    main(**vars(parser.parse_args()))
