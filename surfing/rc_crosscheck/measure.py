"""Apply the same pulse and receiver checks to collapsed and distributed wires."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.dot import handoffs, timing_quality
from surfing.compact_rc.measure import extrema
from surfing.compact_wire.measure import common_reads, half_supply_overlap, launch, phases, pulse_quality
from surfing.extracted.check import audit
from surfing.extracted.network import pin_names
from surfing.padfree.run import qualify
from surfing.rc_crosscheck.compare import BUILD, digest, distributed, sources
from surfing.rc_crosscheck.transient import TRIALS, VIEWS, prepare
from surfing.tile.run import graph
from surfing.tile.trace import edges, events, payload_sha256, read_raw


def alias_signals(graph, signals):
    """Each shorted pin sees the same saved samples as its physical net."""
    if signals.keys() != graph["nets"].keys():
        raise ValueError("missing or unexpected collapsed voltage")
    names = pin_names(graph)
    return {names[p]: signals[n] for n, pins in graph["nets"].items() for p in pins}


def troughs(time, signals, traces, pair, vdd):
    """Give the quietest sample between consecutive pulses and its time."""
    pulses = events(pair, traces)
    rows = []
    for j, (prev, nxt) in enumerate(zip(pulses, pulses[1:])):
        left = bisect_right(time, prev[0]+prev[1])
        right = bisect_left(time, nxt[0])
        if left >= right:
            rows.append(dict(after_event=j, no_gap=True))
            continue
        low = [(max(signals[p][k] for p in pair), k) for k in range(left, right)]
        volts, k = min(low)
        rows.append(dict(after_event=j, time_ps=round(time[k], 3),
                         trough_v=round(volts, 5), margin_mv=round((vdd*.1-volts)*1000, 3),
                         below_threshold_samples=sum(v < .1*vdd for v, _ in low)))
    return rows


def alternate(d, time, signals, roots, center):
    """Check a second capture phase with the same guard and waveform."""
    trials, valid, common = phases(dict(d, carry_read_ps=center), time, signals, roots)
    targets = (center-20, center, center+20)
    selected = [{k:t.get(k) for k in ("delay_ps", "bad_bits", "failure")}
                for t in trials if t["delay_ps"] in targets]
    guarded = all(t in valid for t in targets) and any(
        a <= targets[0] and targets[-1] <= b for a, b in common)
    return dict(alternate_read_ps=center, alternate_trials=selected, alternate_guarded=guarded)


def bit_bands(d, time, signals, roots):
    expected = [graph.reference(d["name"], w) for w in d["source"]["words"]]
    bits = {}
    for i, pin in enumerate(d["pins"]["q"]):
        values = [(word >> i) & 1 for word in expected]
        bands = common_reads(time, signals, [pin], values, roots, d["supply_v"])
        bits[pin] = [[round(t, 3) for t in band] for band in bands]
    return bits


def assess(d, time, signals, current):
    vdd = d["supply_v"]
    src = d["source"]
    roots = [src["rise_ps"]+i*src["period_ps"] for i in range(len(src["words"]))]
    traces = {n:edges(time, volts, vdd/2) for n, volts in signals.items()}
    # audit() includes a 2T capture trial. Apply the pad-free comparison's
    # fixed read phase and guards separately from the electrical checks.
    pulses = audit(d, time, signals)
    trials, delays, common = phases(d, time, signals, roots)
    hold = launch(d, time, signals, roots)
    errors = dict(pulses["errors"])
    errors.pop("q", None)
    if not delays:
        errors["q"] = 1
    if hold["failures"]:
        errors["launch"] = len(hold["failures"])
    quality = pulse_quality(d, time, signals)
    for name in ("taps", "timing"):
        low = quality[name]["max_reset"]
        if low and low["volts"] >= .1*vdd:
            errors[name+"_reset"] = 1
    timing = timing_quality(d, time, signals, traces)
    if timing["failures"]:
        errors["timing_reset"] = len(timing["failures"])
    guarded = [t for t in delays if t % 10 == 0 and t-20 in delays and t+20 in delays
               and any(a <= t-20 and t+20 <= b for a, b in common)]
    fixed = d["carry_read_ps"]
    selected = [{k:row[k] for k in ("delay_ps", "bad_bits", "reads", "failure") if k in row}
                for row in trials if row["delay_ps"] in (fixed-20, fixed, fixed+20)]
    energy = -vdd*sum((b-a)*(x+y)/2 for a, b, x, y in zip(time, time[1:], current, current[1:]))
    result = dict(source=src, errors=errors, verdict="fail" if errors else "pass",
                  quality=quality, data_extrema=extrema(time, signals, traces),
                  common_q_bands_ps=common, fixed_read_ps=fixed, guarded_read_ps=guarded,
                  fixed_trials=selected, handoffs=handoffs(d, traces),
                  half_supply=half_supply_overlap(d, time, signals),
                  energy_per_launch_pj=round(energy/len(roots), 6),
                  min_hold_ps=hold["min_hold_ps"], min_setup_ps=hold["min_setup_ps"])
    qualify(result)
    overlap = result.pop("half_supply")
    if src["period_ps"] == 680:
        result["per_bit_q_bands_ps"] = bit_bands(d, time, signals, roots)
        if fixed == 1960:
            result.update(alternate(d, time, signals, roots, 1950))
        else:
            result["old_arithmetic_during_tx"] = [
                row["old_arithmetic_high"] for row in overlap.get("tx", [])]
    if d["annotation"]["route"] == "dot4_pack134":
        # Compare the same assist pins and heavy rail when other extrema move.
        result["pair139"] = {
            pair[1]:troughs(time, signals, traces, pair, vdd)
            for pair in (("t139", "n139"), ("pin_xg188_bt", "pin_xg188_bf"))}
        result["edges"] = {pin:traces[pin] for pin in
                           ("f100", "f139", "f159", "n139", "t139", "t179", "pin_xg188_bf")}
        result["f100_at_90_percent"] = edges(time, signals["f100"], .9*vdd)
    else:
        result["launch"] = hold
        result["worst_pair"] = troughs(
            time, signals, traces, result["data_extrema"]["highest_trough"]["pair"], vdd)
        result["edges"] = {p:traces[p] for p in ("n216", "n92", "f153", "f100")}
        result["weak_peaks"] = {
            p: min(t["peak_v"]) for p, t in sorted(traces.items())
            if re.fullmatch(r"[tnf]\d+|pin_xg\d+_[abc][tf]|pin_xrx\d+_(one|zero)", p)
            and min(t["peak_v"], default=vdd) < .9*vdd}
    if result["errors"]:
        result["first"] = {k:v for k, v in pulses["first"].items() if k != "q"}
    return result


def measure(folder, top, view, trial="tt640"):
    source = sources(top)[0]
    if trial not in ("tt640", "challenge"):
        source = source.with_name(f"routed_{trial}.json")
    reference = json.loads(source.read_text())
    route = BUILD/f"compact_route/dot4_{top}"
    if trial == "challenge":
        control = distributed(route, trial)
        reference.update(source=control["source"], fixed_read_ps=control["carry_read_ps"],
                         deck_sha256=sha256(control["deck"].encode()).hexdigest())
    if view == "distributed":
        d = distributed(route, trial)
        d["carry_read_ps"] = reference["fixed_read_ps"]
    else:
        d = prepare(top, view, trial)
        if d["annotation"]["reference_deck_sha256"] != reference["deck_sha256"]:
            raise ValueError("changed distributed deck")
    if d["carry_read_ps"] != reference["fixed_read_ps"] or d["source"] != reference["source"]:
        raise ValueError("changed words or capture phase")
    raw = folder/"trace.raw"
    with raw.open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    if (folder/"run.sp").read_text() != d["deck"] or version != reference["ngspice"]:
        raise ValueError("SPICE deck or simulator changed")
    models = digest(folder/"models.spice")
    if models != reference["includes_sha256"]["models.spice"]:
        raise ValueError("different SKY130 model card")
    includes = {"models.spice":models}
    if view == "distributed":
        includes["and.spice"] = digest(folder/"and.spice")
        if includes["and.spice"] != reference["includes_sha256"]["and.spice"]:
            raise ValueError("changed device wrappers")
    for filename, text in d["cell_files"].items():
        if (folder/filename).read_text() != text:
            raise ValueError(f"changed include {filename}")
        includes[filename] = digest(folder/filename)
    if set(re.findall(r'^\.include "(.*)"$', d["deck"], re.M)) != includes.keys():
        raise ValueError("unverified include in transistor deck")
    time, signals = read_raw(raw, d["source"]["stop_ps"])
    current = signals.pop("i(vdd)")
    if view != "distributed":
        signals = alias_signals(json.loads((route/"graph.json").read_text()), signals)
    result = assess(d, time, signals, current)
    result.update(annotation=d["annotation"], view=view, corner=d["corner"], supply_v=d["supply_v"],
                  temperature_c=d["temperature_c"], step_ps=d["step_ps"], ramp_ps=reference["ramp_ps"],
                  data_offset_ps=d["data_offset_ps"], samples=len(time), ngspice=version,
                  deck_sha256=digest(folder/"run.sp"), includes_sha256=includes,
                  samples_sha256=payload_sha256(raw))
    if trial == "challenge":
        result["challenge_sha256"] = digest(Path(__file__).with_name("challenge.py"))
    elif view == "distributed":
        for key in ("deck_sha256", "samples_sha256", "quality", "data_extrema", "source",
                    "common_q_bands_ps", "guarded_read_ps", "verdict", "errors", "fixed_trials",
                    "energy_per_launch_pj", "min_setup_ps", "min_hold_ps"):
            if json.loads(json.dumps(result[key])) != reference[key]:
                raise ValueError(f"archived {key} did not reproduce")
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--view", choices=(*VIEWS, "distributed"), required=True)
    parser.add_argument("--top", choices=("pack134", "padfree", "folded"), default="pack134")
    parser.add_argument("--trial", choices=TRIALS, default="tt640")
    args = parser.parse_args()
    print(json.dumps(measure(args.folder, args.top, args.view, args.trial), indent=2, allow_nan=False))
