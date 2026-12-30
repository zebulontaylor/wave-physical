"""Compare the same six tile launches with and without a threshold split."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean import connected
from surfing.lean_ocv.offsets import BUILD, alter, tile_offsets, verify
from surfing.lean_pvt import run as pvt
from surfing.lean_pvt.signals import clocks
from surfing.optimized.rates import read_trial
from surfing.review.phase import stored_edges
from surfing.tile.measure import check_q, expected, span
from surfing.tile.trace import events
from surfing.trim.run import aperture

TAIL3 = {"tt480_tail3_w095": (480, 1540), "tt460_tail3_w095": (460, 1520),
         "tt440_tail3_w095": (440, 1500)}
CASES = ("strong_gds", "inset_gds", "tt_w095", *TAIL3)


def circuit(case):
    if case in TAIL3:
        period, read = TAIL3[case]
        d = connected.design.drive(connected.circuit("tail3_w095", period), 70)
        return "inset_gds", d, read
    if case == "tt_w095":
        kind, d = pvt.circuit(case)
        if kind != "cut2" or pvt.PROFILE != "inset_gds" or d["wn"] != .95:
            raise ValueError("expected the inset tile with 0.95 µm timing inverters")
        return pvt.PROFILE, d, pvt.CASES[case][3]
    d = connected.design.drive(connected.circuit("cut2", 480), 70)
    return case, d, 1480 if case == "inset_gds" else 1460


def summarize(report):
    keys = ("accepted", "launch_guard_passed", "input_margins", "data_gaps", "ngspice",
            "deck_sha256", "includes_sha256", "samples_sha256", "samples", "graph_sha256",
            "supply_energy_pj", "guard_ps", "q", "failure")
    result = {k: report[k] for k in keys if k in report}
    if "levels" in report:
        levels = report["levels"]
        result.update(
            min_data_peak_v=min(x["min_data_peak_v"] for x in levels),
            min_timing_leaf_peak_v=min(x["min_fast_peak_v"] for x in levels),
            min_data_width_ps=min(x["data_width_ps"][0] for x in levels),
            min_half_supply_gap_ps=min(x["min_low_gap_ps"] for x in levels),
            max_inactive_v=max(x["max_inactive_v"] for x in levels),
            min_lead_ps=min(x["before_first_old_output_ps"] for x in report["overlap"]),
            output_rise_ps=[x["rise_ps"] for x in report["outputs"]])
    if "limits" in report:
        result["min_fast_overlap_ps"] = min(
            x["with_fast"]["ps"] for x in report["limits"].values())
    return result


def pulses(d, report):
    """Keep pulse loss separate from a weak pulse that crossed half supply."""
    graph, traces = d["graph"], report["edges"]
    truth = [expected(graph, word) for word in d["source"]["words"]]
    runts, wrong = [], []
    for i in range(len(truth[0])):
        pair = (f"t{i}", f"n{i}")
        sequence = [p[2] for p in events(pair, traces)]
        want = [word[i] for word in truth]
        if sequence != want:
            wrong.append(dict(gate=i, expected=want, measured=sequence))
        for pin in pair:
            wave = traces[pin]
            for t, peak in zip(wave["rise_ps"], wave["peak_v"], strict=True):
                if peak < .9*d["supply_v"]:
                    runts.append(dict(pin=pin, rise_ps=t, peak_v=peak))
    return dict(runts=runts, wrong_sequences=wrong)


def xor3(d, report, time, signals, bit, launch):
    """Measure input overlap and peak even when an expected pulse disappears."""
    graph, source = d["graph"], d["source"]
    gate = graph["outputs"][bit]
    node = next(n for n in graph["nodes"] if n["id"] == gate)
    truth = expected(graph, source["words"][launch])
    traces = report["edges"]
    inputs = [events((f"t{i}", f"n{i}"), traces) for i in node["args"]]
    if (node["op"] != "sxor3" or any(len(seq) != len(source["words"]) for seq in inputs)
            or [seq[launch][2] for seq in inputs] != [truth[i] for i in node["args"]]):
        raise ValueError("different XOR3 input sequence")
    ready = max(seq[launch][0] for seq in inputs)
    end = min(sum(seq[launch][:2]) for seq in inputs)
    tap = traces[f"f{gate}"]
    start, stop = tap["rise_ps"][launch], tap["fall_ps"][launch]
    pin = ("t" if truth[gate] else "n") + str(gate)
    peak = max(v for t, v in zip(time, signals[pin], strict=True)
               if ready <= t < ready+source["period_ps"]/2)
    return dict(bit=bit, launch=launch, pin=pin, inputs=node["args"], ready_ps=ready,
                assist_ps=[start, stop], overlap_ps=round(end-ready, 3),
                assist_overlap_ps=round(min(end, stop)-max(ready, start), 3),
                peak_v=round(peak, 5))


def window(intervals):
    low = max(pair[0] for pair in intervals)
    high = min(pair[1] for pair in intervals)
    return dict(stable_ps=[low, high], guarded_ps=[low+20, high-20] if high-low >= 40 else None)


def staggered(d, report, time, signals):
    """Check each Q separately at one fixed delay per output group."""
    pins = d["pins"]
    roots = report["edges"]["clk"]["rise_ps"]
    words = [connected.measure.graph.reference("tile", w) for w in d["source"]["words"]]
    groups = []
    for bits, read in [([0, 1, 2, 3, 4, 5, 6], 1440), ([7, 8, 9], 1560)]:
        windows, failures = {}, {}
        for bit, pin in enumerate(pins["q"]):
            if bit % 10 not in bits:
                continue
            selected = {k: [pins[k][bit]] for k in ("q", "outputs")}
            try:
                q = check_q(time, signals, report["edges"], selected, [w >> bit & 1 for w in words],
                            [t+read for t in roots], d["supply_v"])
                stored_edges(report, time, signals, [pin])
            except ValueError as err:
                failures[pin] = str(err)
                continue
            windows[pin] = window([[round(x-t, 3) for x in s["stable_ps"]]
                                   for s, t in zip(q, roots, strict=True)])["stable_ps"]
        group = dict(bits=bits, read_ps=read, by_pin_ps=windows, failures=failures)
        if not failures:
            group.update(window(list(windows.values())))
            lo, hi = group["stable_ps"]
            group.update(guard_ps=[read-lo, hi-read])
        groups.append(group)
    return groups


def compare(a, b, paired):
    """Compare matched launches at 50% supply. Keep the rows separate."""
    def deltas(xs, ys):
        return [round(y-x, 3) for x, y in zip(xs, ys, strict=True)]

    rows = []
    for i in (0, 1):
        stages = []
        for level, leaves in enumerate(a["pins"]["leaves"][1:], 1):
            # The two trees per row occupy one half of the level. Check
            # this ordering independently against the output cones in tests.
            pins = leaves[len(leaves)*i//2:len(leaves)*(i+1)//2]
            rise, fast, excluded = [], [], []
            for pin in pins:
                pair = ("t"+pin[1:], "n"+pin[1:])
                first, second = events(pair, a["edges"]), events(pair, b["edges"])
                if [p[2] for p in first] != [p[2] for p in second]:
                    excluded.append(int(pin[1:]))
                    continue
                rise.extend(deltas([p[0] for p in first], [p[0] for p in second]))
                fast.extend(deltas(a["edges"][pin]["rise_ps"], b["edges"][pin]["rise_ps"]))
            phases = [x-y for x, y in zip(rise, fast, strict=True)]
            stages.append(dict(level=level, events=len(rise), excluded=excluded, data_ps=span(rise),
                               fast_ps=span(fast), data_minus_fast_ps=span(phases)))
        if "outputs" not in b or "outputs" not in a:
            rows.append(dict(row=i, stages=stages))
            continue
        bits = slice(20*i, 20*i+20)
        rise = [dt for x, y in zip(a["outputs"], b["outputs"], strict=True)
                for dt in deltas(x["rise_ps"][bits], y["rise_ps"][bits])]
        width = [dt for x, y in zip(a["outputs"], b["outputs"], strict=True)
                 for dt in deltas(x["width_ps"][bits], y["width_ps"][bits])]
        q = [dt for pin in a["pins"]["q"][bits] for key in ("rise_ps", "fall_ps")
             for dt in deltas(a["edges"][pin][key], b["edges"][pin][key])]
        rows.append(dict(row=i, output_rises=len(rise), earlier=sum(t < 0 for t in rise),
                         later=sum(t > 0 for t in rise), output_rise_ps=span(rise),
                         output_width_ps=span(width), q_changes=len(q), q_edge_ps=span(q),
                         stages=stages))
    taps = [dt for pins in a["pins"]["spines"] for pin in pins
            for dt in deltas(a["edges"][pin]["rise_ps"], b["edges"][pin]["rise_ps"])]
    shared = [r["common"]["stable_ps"] for r in paired if "common" in r]
    return dict(rows=rows, spine_rise_ps=span(taps), common=window(shared) if len(shared) == 2 else None)


def trial(profile, d, delay, shifts, folder, saved, *, kind="cut2"):
    probes = [prefix+str(n["id"]) for n in d["graph"]["nodes"] for prefix in "tnf"]
    circuit = dict(d, deck=alter(d["deck"], shifts), probes=probes)
    connected.simulate(circuit, profile, folder, saved)
    verify(shifts, (folder / "run.log").read_text())
    period = d["source"]["period_ps"]
    report = connected.measure_design(circuit, kind, profile, folder, shift=delay-3*period)
    result = summarize(report)
    result["pulses"] = pulses(d, report)
    time, signals = connected.read_raw(folder / "trace.raw", d["source"]["stop_ps"])
    result["clock_pulses"] = clocks(circuit, time, signals, allow_runts=True)
    result["xor3"] = [xor3(d, report, time, signals, bit, launch)
                      for bit, launch in ((7, 1), (17, 1), (8, 4))]
    result["staggered"] = staggered(circuit, report, time, signals)
    common = aperture(circuit, time, signals)
    if "raw_read_ps" in common:
        result["common"] = window([common["raw_read_ps"]])
    controls = result["read_controls"] = []
    reads = {2*period, 3*period, 1460, 1480, delay}
    if kind == "tail3_w095":
        reads.update((1500, 1538, 1540))
        if report["accepted"]:
            result["all_inputs_before_first_output"] = pvt.check_overlap(report, circuit)
    for read in sorted(reads):
        check = read_trial(circuit, time, signals, report["edges"], *divmod(read, period))
        control = dict(read_ps=read, center_ok=check["passed"])
        if check["passed"]:
            q = check["q"]
            control["guard_ps"] = [
                round(min(s["time_ps"]-s["stable_ps"][0] for s in q), 3),
                round(min(s["stable_ps"][1]-s["time_ps"] for s in q), 3)]
        else:
            control.update(
                wrong=sum(s["wrong_mask"].bit_count() for s in check["samples"]),
                unsettled=sum(s["unsettled_mask"].bit_count() for s in check["samples"]))
        controls.append(control)
    return report, result


def run(case, nominal, review):
    folder = BUILD / case
    profile, d, delay = circuit(case)
    shifts = tile_offsets(d["graph"], profile)
    kind = "tail3_w095" if case in TAIL3 else "cut2"
    data = dict(profile=profile, design=kind, source=d["source"], step_ps=d["step_ps"],
                supply_v=d["supply_v"], corner=d["corner"], temperature_c=d["temperature_c"],
                data_offset_ps=d["data_offset_ps"], read_ps=delay, spine_wn_um=d["wn"],
                data_pairs=len(d["graph"]["inputs"])+len(d["graph"]["nodes"]),
                timing_leaves=sum(map(len, d["pins"]["leaves"])),
                verified_devices_by_mv={str(round(v*1000)): n for v, n in Counter(shifts.values()).items()})
    a, data["nominal"] = trial(profile, d, delay, {}, nominal or folder / "nominal",
                               review or nominal is not None, kind=kind)
    print("Nominal Q guards (ps)", a.get("guard_ps", a.get("failure")), flush=True)
    b, data["split"] = trial(profile, d, delay, shifts, folder / "split", review, kind=kind)
    for key in ("includes_sha256", "graph_sha256", "ngspice", "source", "pins"):
        if a[key] != b[key]:
            raise ValueError(f"mismatched {key}")
    data["split_minus_nominal"] = compare(a, b, [data["nominal"], data["split"]])
    output = folder / "results.json"
    output.write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")
    print(output, b["accepted"], b.get("failure", b.get("guard_ps")))
    return int(not all(r["accepted"] and r.get("all_inputs_before_first_output", True)
                       for r in (data["nominal"], data["split"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("--nominal", type=Path, help="reuse a complete lean transient")
    parser.add_argument("--review", action="store_true", help="remeasure existing waveforms")
    args = parser.parse_args()
    raise SystemExit(run(args.case, args.nominal, args.review))
