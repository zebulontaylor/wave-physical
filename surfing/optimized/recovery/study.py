"""Probe the output buffer driving Q39 under measured and fitted TT pulse trains."""

from argparse import ArgumentParser
from bisect import bisect_left
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parents[3] / "wave-eda")]
from surfing.native.__main__ import Experiment
from surfing.native.fitted import witness
from surfing.optimized.archive import demand
from surfing.optimized.run import BUILD, circuit, simulate, stage_deck
from surfing.optimized.rates import dump
from surfing.tile.trace import edges, events, payload_sha256, read_raw

ROOT = BUILD / "recovery"
PINS = ("a", "b", "fast", "yt", "yf", "xg.gt", "xg.gf", "xg.xt.pre", "xg.xf.pre", "q")
VDD = 1.8
PAIRS = (203, 8402)


def design(period):
    d = circuit("tile", "fanout", "tt", period=period, taper=True, wn=1.15)
    g = d["graph"]
    demand(g["outputs"][39] == 1779 and g["nodes"][-1] == dict(
        id=1779, level=14, op="sbuf", args=[1710]), "wrong receiver cone")
    return d


def sources(pin, points):
    if len(points) == 1:
        return f"V{pin} {pin} 0 0"
    return "\n".join([f"V{pin} {pin} 0 PWL(", *(f"+ {t:.9f}p {v:.12g}" for t,v in points), "+ )"])


def bench(d, inputs, stop):
    top = d["deck"].split("Vclk clk", 1)[0]
    parts = [top, "Vclear clear 0 PWL(0 1.8 100p 1.8 130p 0)"]
    for pin, points in inputs.items():
        if any(t2 <= t for (t,_), (t2,_) in zip(points, points[1:])):
            raise ValueError(f"overlapping sources on {pin}")
        parts.append(sources(pin, points))
    parts += ["Xg a b fast yt yf vdd sbuf", "Ct yt 0 3f", "Cf yf 0 3f",
              "Xrx yt yf clear q vdd surf_rx", "Cq q 0 6f",
              ".save " + " ".join(f"v({p})" for p in PINS),
              ".control", "set num_threads=1", f"tran 1p {stop}p 0 1p",
              "write trace.raw all", "quit", ".endc", ".end", ""]
    return dict(d, deck="\n".join(parts))


def transient(d, name, inputs, stop, run):
    spec = bench(d, inputs, stop)
    path = ROOT / name
    if run:
        stage_deck(spec, path)
        simulate(path)
    demand((path / "run.sp").read_text() == spec["deck"], "stale probe deck")
    stamp = dict(deck_sha256=sha256(spec["deck"].encode()).hexdigest(),
                 samples_sha256=payload_sha256(path / "trace.raw"))
    return stamp, *read_raw(path / "trace.raw", stop)


@cache
def fitted(period, launch):
    base = HERE.parent / "rates" / f"tt{period}"
    d = design(period)
    cells = json.loads((HERE.parents[1] / "fitted/tt.json").read_bytes())
    case = Experiment(d["graph"], cells, base / "timing.json", profile="fanout/1.15",
                      tx=base / "tx4.json", cycles=3, phase=period/2)
    timing, _, _ = case.stimuli(launch+2)
    frames = []
    for j in range(launch-3, launch+2):
        w = witness(case, "trigger", "recovery", j, 1779, 0)
        pulse = w["input_pulses"][0]
        row = timing["pulses"][-1]
        end = len(timing["pulses"]) - 1
        root = timing["root_ps"][0] + j*period
        frames.append(dict(launch=j, word=w["words"][2], bit=pulse["bit"],
                           data_ps=round(pulse["rise_ps"]-root, 6),
                           width_ps=round(pulse["width_ps"], 6),
                           fast_ps=round(row["rise_ps"][-1] + (j-end)*period-root, 6),
                           fast_width_ps=row["width_ps"][-1]))
    return d, frames


def train(frames, period, earlier):
    # Keep both pulse widths and each data-to-assist relationship fixed.
    # Move only the final two words to shorten one local interval.
    points = {k:[(0,0)] for k in ("a", "b", "fast")}
    reads = []
    for j, f in enumerate(frames):
        root = 300 + j*period - (earlier if j >= 3 else 0)
        reads.append(root+3.5*period)
        for pin, rise, width in (("a" if f["bit"] else "b", f["data_ps"], f["width_ps"]),
                                 ("fast", f["fast_ps"], f["fast_width_ps"])):
            start = root + rise
            points[pin].extend(((start-40, 0), (start+40, VDD),
                                (start+width-40, VDD), (start+width+40, 0)))
    return points, reads


def state(time, samples, threshold, direction, start, end):
    """Interpolate one threshold crossing after the active edge."""
    for k in range(max(1, bisect_left(time, start)), bisect_left(time, end)):
        a, b = samples[k-1], samples[k]
        if (a < threshold <= b if direction > 0 else b <= threshold < a):
            return time[k-1] + (threshold-a) * (time[k]-time[k-1]) / (b-a)
    return None


def intervals(time, tr, drive=None, guards=None, *, measure_window=False):
    records = {p:edges(time, v, .5*VDD) for p,v in tr.items()}
    if drive is None:
        drive = events(("a","b"), records)
    if guards is None:
        guards = [388]*len(drive)
    output = events(("yt","yf"), records)
    result = dict(input_bits=[p[2] for p in drive], output_bits=[p[2] for p in output])
    result["peak_v"] = [round(max(tr["yt" if bit else "yf"][bisect_left(time,t):bisect_left(time,t+w)]), 5)
                        for t,w,bit in output]
    result["valid_pulses"] = (result["input_bits"] == result["output_bits"] and
                               min(result["peak_v"], default=0) >= .9*VDD)
    valleys = []
    for (a, width, _), (b, _, _) in zip(output, output[1:]):
        lo, hi = bisect_left(time, a+width), bisect_left(time, b)
        valleys.append(round(min((max(tr["yt"][k], tr["yf"][k]) for k in range(lo,hi)),
                                 default=VDD), 5))
    result["valleys_v"] = valleys
    if max(valleys, default=0) > .1*VDD:
        result["valid_pulses"] = False
    if not result["valid_pulses"]:
        return result
    intervals = []
    for j, ((trigger, _, bit), (rise, width, _)) in enumerate(zip(drive, output, strict=True)):
        if j == len(drive)-1:
            break
        following = drive[j+1][0]
        fall = rise+width
        start, end = bisect_left(time, fall), bisect_left(time, following)
        low = state(time, tr["yt" if bit else "yf"], .1*VDD, -1, fall, following)
        def reset_complete(k):
            return (max(tr[p][k] for p in PINS[3:5]) <= .1*VDD
                    and min(tr[p][k] for p in PINS[5:9]) >= .9*VDD)
        first = next((k for k in range(start, end) if reset_complete(k)), None)
        ready = time[first] if first is not None else None
        reset = "xg.xt.pre" if bit else "xg.xf.pre"
        node = "xg.gt" if bit else "xg.gf"
        row = dict(bit=bit, trigger_ps=trigger, next_trigger_ps=following,
                   delay_ps=rise-trigger, high_ps=width, fall_ps=fall,
                   gap_ps=output[j+1][0]-fall, low_ps=low, ready_ps=ready,
                   node_recharged_ps=state(time,tr[node],.9*VDD,1,rise,following),
                   reset_released_ps=state(time,tr[reset],.9*VDD,1,fall,following),
                   fall_to_low_ps=low-fall if low else None,
                   low_to_ready_ps=ready-low if ready and low else None,
                   ready_to_trigger_ps=following-ready if ready else None,
                   ready_to_rise_ps=output[j+1][0]-ready if ready else None,
                   elapsed_ps=ready-trigger if ready else None,
                   spacing_ps=following-trigger, guard_margin_ps=following-trigger-guards[j])
        if measure_window:
            # An input can disturb a discharged rail before its 50% crossing.
            # Count only the first consecutive run of samples inside all bands.
            if first is not None:
                stop = next((k for k in range(first+1, end) if not reset_complete(k)), end)
                row["ready_window_ps"] = time[stop-1] - ready
            else:
                row["ready_window_ps"] = 0
        intervals.append({k:round(v, 3) if isinstance(v,float) else v for k,v in row.items()})
    result["intervals"] = intervals
    return result


def pair(period, launch, earlier, run):
    d, frames = fitted(period, launch)
    points, reads = train(frames, period, earlier)
    stop = 300+8*period+800
    stamp, time, tr = transient(d, f"tt{period}_{launch}_early{earlier}", points, stop, run)
    r = intervals(time, tr)
    q = []
    for t in reads:
        i = bisect_left(time, t)
        v = tr["q"][i-1:i+1]
        q.append(0 if max(v) <= .1*VDD else 1 if min(v) >= .9*VDD else None)
    r.update(stamp, q=q, earlier_ps=earlier, launch=launch, period_ps=period,
             target_spacing_ps=round(period + frames[3]["data_ps"] - frames[2]["data_ps"] - earlier, 3),
             correct_q=q == [f["bit"] for f in frames])
    if not earlier:
        r["stimuli"] = frames
    return r


def measured(period, run):
    """Use recorded analog pins, including their slew, to check the loaded probe."""
    label = "460ps_d41" if period == 460 else "450ps"
    d = design(period)
    dest = BUILD / "rates" / "tt" / label
    stop = d["source"]["stop_ps"]
    raw = dest / "trace.raw"
    when, values = read_raw(raw, stop)
    pins = {"a":"t1710", "b":"n1710", "fast":"f1779"}
    points = {pin:list(zip(when, values[node], strict=True)) for pin,node in pins.items()}
    stamp, time, v = transient(d, "pins_"+label, points, stop, run)
    result = intervals(time, v)
    result.update(stamp, period_ps=period, source_sha256=payload_sha256(raw))
    agreement = {}
    for name, pin in (("yt","t1779"), ("yf","n1779"), ("q","q39")):
        full = edges(when, values[pin], .9)
        local = edges(time, v[name], .9)
        error = max((abs(a-b) for field in ("rise_ps","fall_ps")
                     for a,b in zip(full[field], local[field], strict=True)), default=0)
        agreement[name] = dict(full=full, probe=local, max_crossing_error_ps=round(error, 3))
    result["agreement"] = agreement
    return result


def generate(run):
    controls = [measured(period, run) for period in (450, 460)]
    witnesses = [pair(period, launch, 0, run) for period in (460, 450) for launch in PAIRS]
    compressed = []
    for delta in (10, 20, 30, 40, 60, 80, 100, 120, 130):
        row = pair(450, 8402, delta, run)
        if "intervals" in row:
            row["target"] = row.pop("intervals")[2]
        compressed.append(row)
        if not row["valid_pulses"] or not row["correct_q"]:
            break
    return dict(source="sbuf 1779", driver=1710, receiver_bit=39, supply_v=VDD,
                step_ps=1, calibrated_slew_ps=80, table_guard_ps=388,
                recorded_pins=controls, fitted_inputs=witnesses, compressed=compressed)


def audit(data):
    for row in data["recorded_pins"]:
        demand(row["valid_pulses"], "probe disagrees with measured polarity or amplitude")
        for pin, details in row["agreement"].items():
            demand(details["max_crossing_error_ps"] < 10, f"poor pin replay on {pin}")
    for row in data["fitted_inputs"]:
        period, launch = row["period_ps"], row["launch"]
        _, frames = fitted(period, launch)
        demand(frames == row["stimuli"], "different replay operands")
        demand(row["valid_pulses"] and row["correct_q"], "fitted input failed")
        observed = row["intervals"][2]
        target = period + frames[3]["data_ps"] - frames[2]["data_ps"]
        demand(abs(observed["spacing_ps"]-target) <= .002, "wrong recovered interval")
        demand((observed["guard_margin_ps"] < 0) == (period == 450), "unexpected guard result")
        if observed["ready_ps"] is not None:
            parts = ("delay_ps", "high_ps", "fall_to_low_ps", "low_to_ready_ps", "ready_to_trigger_ps")
            demand(abs(sum(observed[k] for k in parts)-target) < .005, "inconsistent timing budget")
    for row in data["compressed"]:
        demand(abs(row["target_spacing_ps"] + row["earlier_ps"] - 385.673) < .002,
               "mismatched phase compression")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="simulate and save to build/")
    parser.add_argument("--capture", action="store_true", help="archive after raw remeasurement")
    args = parser.parse_args()
    path = HERE / "results.json"
    if args.run or args.capture:
        data = generate(args.run)
        if args.run:
            dump(ROOT / "results.json", data)
        if args.capture:
            demand(data == json.loads((ROOT / "results.json").read_bytes()), "measurements changed")
            audit(data)
            dump(path, data)
    else:
        data = json.loads(path.read_bytes())
    audit(data)
    print("PASS gate 1779 timing and arithmetic")


if __name__ == "__main__":
    main()
