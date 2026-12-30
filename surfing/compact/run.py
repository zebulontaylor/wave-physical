"""Simulate and archive connected compact 2×2 tiles."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact.design import BUILD, HERE, circuit, drive, run
from surfing.optimized.assessment import three_words
from surfing.optimized.failure import diagnose
from surfing.optimized.rates import dump, read_trial
from surfing.review.phase import check_includes, stored_edges
from surfing.tile.measure import overlap, transactions
from surfing.tile.trace import edges, events, read_raw
from surfing.model import Pulse, enable

# Each schedule ends with the designated read. Earlier reads use the same trace.
CASES = {
    "tt_720": ("fused", 720, [(2, 0)]),
    "tt_480": ("fused", 480, [(2, 0), (2, 240), (3, 0)]),
    "pruned_psbuf_tt_480": ("pruned_psbuf", 480, [(2, 0), (2, 240), (3, 0)]),
    "cut2_psbuf_tt_480": ("cut2_psbuf", 480, [(2, 0), (2, 240), (3, 0)]),
}
DRIVE_PS = {}


def input_margins(d, time, signals):
    """Separate each changing 30 ps input ramp from its two neighboring launch pulses."""
    return ramp_guards(d, *[transmitters(d, time, signals, v) for v in (.1, .5)])


def transmitters(d, time, signals, level):
    return {pin: edges(time, signals[pin], d["supply_v"]*level)
            for pin in d["pins"]["leaves"][0]}


def ramp_guards(d, low, half):
    words = d["source"]["words"]
    period = d["source"]["period_ps"]
    offset = d.get("data_offset_ps", -(period//5))
    result = dict(data_center_ps=offset, ramp_ps=30)
    for pct, traces in ((10, low), (50, half)):
        before, after, starts, ends = [], [], [], []
        for bit, pin in enumerate(d["pins"]["leaves"][0]):
            mark = traces[pin]
            for j, (start, end, word) in enumerate(zip(mark["rise_ps"], mark["fall_ps"],
                                                       words, strict=True)):
                root = d["source"]["rise_ps"] + j*period
                starts.append(start-root)
                ends.append(end-root)
                if j and (word ^ words[j-1]) >> bit & 1:
                    before.append((start-(root+offset+15), bit, j))
                    after.append((root+offset-15-mark["fall_ps"][j-1], bit, j))

        def witness(samples):
            guard, bit, launch = min(samples)
            return dict(ps=round(guard, 3), bit=bit, new_word=launch)

        result[f"tx_{pct}pct"] = dict(
            rising_ps=[round(min(starts), 3), round(max(starts), 3)],
            falling_ps=[round(min(ends), 3), round(max(ends), 3)],
            changed_bits=len(before), ramp_end_to_rise=witness(before),
            fall_to_next_ramp=witness(after))
    return result


def coincidences(d, time, signals, kind):
    """Time the selected conducting branch and its local timing pulse at 50%."""
    graph = d["graph"]
    half = d["supply_v"]/2
    traces = {name: edges(time, samples, half)
              for name, samples in signals.items() if name.startswith(("n", "t", "f"))}
    data, records = {}, {}
    for i in range(len(graph["inputs"]) + len(graph["nodes"])):
        records[i] = events((f"t{i}", f"n{i}"), traces)
        data[i] = [Pulse(bit, t, width) for t, width, bit in records[i]]
    limits = {}
    for n in graph["nodes"]:
        i, op = n["id"], n["op"]
        fast = traces[f"f{i}"]
        for j, pulse in enumerate(data[i]):
            args = [data[x][j] for x in n["args"]]
            bit, at, width, _ = enable(op, args)
            if pulse.bit != bit:
                raise ValueError(f"wrong output at {i}, launch {j}")
            start, stop = fast["rise_ps"][j], fast["fall_ps"][j]
            common = min(stop, at+width) - max(start, at)
            relay = op == "sbuf" and kind.endswith("_psbuf")
            key = "psbuf" if relay else op
            times = dict(input_high=width, with_fast=common,
                         output_delay=pulse.rise_ps-(max(start, at) if relay else at))
            result = limits.setdefault(key, {})
            for name, dt in times.items():
                if name not in result or dt < result[name]["ps"]:
                    result[name] = dict(ps=round(dt, 3), gate=i, launch=j)
    products = [n["id"] for n in graph["nodes"] if n["level"] == 1]
    count = len(d["source"]["words"])
    product_rows = transactions(products, records, count)
    outputs = transactions(graph["outputs"], records, count)
    return limits, overlap(graph, product_rows, outputs, records)


def measure(kind, d, dest, reads):
    includes = check_includes(dest, d)
    try:
        r = run.measure(d, dest, check_storage=False)
    except run.Reject as err:
        r = err.report
    if r["includes_sha256"] != includes:
        raise ValueError("unexpected staged library")
    cycles, shift = reads[-1]
    r.update(variant="fused", design_kind=kind, taper=True, keeper=True,
             graph_sha256=run.graph_hash(d["graph"]),
             capture_cycles=cycles, capture_shift_ps=shift)
    time, signals = read_raw(dest / "trace.raw", d["source"]["stop_ps"])
    r["tx_timing"] = transmitters(d, time, signals, .5)
    r["tx_low"] = transmitters(d, time, signals, .1)
    r["input_margins"] = ramp_guards(d, r["tx_low"], r["tx_timing"])
    if kind.startswith("cut"):
        r["output_timing"] = {f"f{i}":edges(time, signals[f"f{i}"], d["supply_v"]/2)
                              for i in d["graph"]["outputs"]}
    if "failure" in r:
        r["diagnostic"] = diagnose(d, dest, cycles=cycles, shift=shift)
        return r
    r["read_trials"] = [read_trial(d, time, signals, r["edges"], c, s) for c, s in reads]
    r["three_words"] = three_words(d, time, signals)
    r["limits"], r["product_overlap"] = coincidences(d, time, signals, kind)
    selected = r["read_trials"][-1]
    if selected["passed"]:
        r["q"] = selected.pop("q")
        stored_edges(r, time, signals)
        r["q_thresholds"] = {
            pin: {str(p): edges(time, signals[pin], d["supply_v"]*(p/100))
                  for p in (10, 90)} for pin in r["pins"]["q"]}
    else:
        r["failure"] = selected["failure"]
    return r


def summary(d, r):
    source, g = d["source"], d["graph"]
    count = len(source["words"])
    period = source["period_ps"]
    delay = r["capture_cycles"]*period + r["capture_shift_ps"]
    result = dict(design=r["design_kind"], period_ps=period, read_ps=delay,
                  input_margins=r["input_margins"],
                  passed="failure" not in r, deck_sha256=r["deck_sha256"],
                  samples_sha256=r["samples_sha256"], launches=count,
                  energy_pj_per_tile=round(r["supply_energy_pj"]/count, 6))
    if "failure" in r:
        return result | dict(failure=r["failure"])
    q = r["q"]
    return result | dict(
        tile_giga_per_s=round(1000/period, 6),
        data_pulses=count*(len(g["inputs"])+len(g["nodes"])),
        timing_leaf_pulses=count*sum(map(len, d["pins"]["leaves"])),
        q_bits=count*len(d["pins"]["q"]),
        min_q_before_ps=round(min(x["time_ps"]-x["stable_ps"][0] for x in q), 3),
        min_q_after_ps=round(min(x["stable_ps"][1]-x["time_ps"] for x in q), 3),
        min_lead_ps=min(x["before_first_old_output_ps"] for x in r["overlap"]),
        min_product_lead_ps=min(x["before_first_old_output_ps"] for x in r["product_overlap"]),
        min_arithmetic_high=min(x["old_arithmetic_high"] for x in r["overlap"]),
        min_lead_two_back_ps=min(x["older"][0]["before_first_old_output_ps"]
                                 for x in r["three_words"]),
        min_peak_v=min(min(x["min_fast_peak_v"], x["min_data_peak_v"]) for x in r["levels"]),
        min_data_width_ps=min(x["data_width_ps"][0] for x in r["levels"]),
        max_inactive_v=max(x["max_inactive_v"] for x in r["levels"]),
        trials=[dict(cycles=x["cycles"], shift_ps=x["shift_ps"], passed=x["passed"])
                for x in r["read_trials"]])


def collect(case, *, simulate=False, save=False):
    kind, period, reads = CASES[case]
    d = circuit(kind, period)
    if case in DRIVE_PS:
        d = drive(d, DRIVE_PS[case])
    dest = BUILD / case
    if simulate:
        dest.mkdir(parents=True, exist_ok=False)
        run.stage_deck(d, dest)
        run.simulate(dest)
    r = measure(kind, d, dest, reads)
    result = dest / "measurements.json"
    if save:
        if json.loads(result.read_bytes()) != r:
            raise ValueError("measurements changed on replay")
        archive = HERE / "traces" / f"{case}.json"
        dump(archive, r, small=True)
        info = summary(d, r)
        info["trace_sha256"] = sha256(archive.read_bytes()).hexdigest()
        dump(HERE / f"{case}.json", info)
    else:
        dump(result, r)
    print(json.dumps(summary(d, r), indent=2))
    return "failure" not in r


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--simulate", action="store_true", help="run ngspice in a new build directory")
    modes.add_argument("--save", action="store_true", help="replay raw samples and archive the checked trace")
    raise SystemExit(0 if collect(**vars(parser.parse_args())) else 1)
