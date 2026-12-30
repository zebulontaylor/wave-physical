"""Measure loaded adder and pulse timing while shifting local device thresholds."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF))

import sweep
from arithmetic import add2
from tile import shared, trace

BUILD = sweep.BUILD / "stress"
WORDS = [0, 15, 1, 5, 3]
LINKS = 7
STAGES = add2.stages(LINKS)
TAPS = [f"f{i}" for i in range(len(STAGES))]
SETTINGS = {
    "tt": dict(period=550, delay=50, width=180, step=4),
    "ff": dict(period=360, delay=35, width=120, step=3),
    "ss": dict(period=1600, delay=130, width=500, step=8),
}
PAIRS = {
    "sxor": ("00", "01", "10", "11"), "sand": ("00", "01", "10", "11"),
    "sbuf": ("tt", "ff"), "smaj": ("abt", "bct", "cat", "abf", "bcf", "caf"),
}


def overrides(data_mv, clock_mv, split):
    """Map threshold magnitude shifts in mV to signed BSIM4 delvto in V."""
    shifts = {}
    if data_mv:
        for i, gates in enumerate(STAGES):
            for j, (out, op, *_) in enumerate(gates):
                # At the carry reconvergence, skew the carry and upper
                # operands in opposite directions through the relay bank.
                mv = data_mv
                if split:
                    if not 1 <= i <= LINKS or j == 0:
                        continue
                    if j in (2, 3):
                        mv = -mv
                for pair in PAIRS[op]:
                    for side in ("top", "bot"):
                        shifts[f"@m.x{out}.x{pair}.x{side}.mfet[delvto]"] = mv / 1000
    if clock_mv:
        for i in range(len(STAGES) + 2):
            for name in (f"fneg{i}", f"fclk{i+1}"):
                for channel, mv in (("n", clock_mv), ("p", -clock_mv)):
                    shifts[f"@m.x{name}.x{channel}.mfet[delvto]"] = mv / 1000
    return shifts


def deck(corner, name, words, assisted, data_mv, clock_mv, split, fine=False):
    options = SETTINGS[corner].copy()
    if fine:
        options["step"] /= 2
    body, stop = add2.deck(corner, name, words=words, assisted=assisted, links=LINKS,
                           tap_options={"wn": 1.4}, shared=True, **options)
    if not assisted and clock_mv:
        raise ValueError("disabled circuit has no timing spine")
    if fine and not assisted:
        # End partway through the last step. At exactly 6250 ps ngspice
        # can request a sub-attosecond step at the end of the idle tail.
        body = body.replace(f" {stop}p 0 {options['step']}p", f" {stop+0.5}p 0 {options['step']}p")
        stop += 0.5
    shifts = overrides(data_mv, clock_mv, split)
    commands = "".join(f"alter {key} = {v}\nprint {key}\n" for key, v in shifts.items())
    if body.count("\ntran ") != 1:
        raise ValueError("cannot identify transient analysis")
    return body.replace("\ntran ", f"\n{commands}tran "), stop, shifts


def run_sim(corner, name, *args):
    body, stop, shifts = deck(corner, name, *args)
    path = BUILD / name
    log = path.with_suffix(".log")
    raw = path.with_suffix(".raw")
    raw.unlink(missing_ok=True)
    path.with_suffix(".sp").write_text(body)
    subprocess.run(["ngspice", "-n", "-b", f"{name}.sp", "-o", log.name],
                   cwd=BUILD, stdout=subprocess.DEVNULL, check=True,
                   env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"})
    text = log.read_text()
    if any(s in text.lower() for s in ("warning", "error", "aborted")):
        raise RuntimeError(f"check simulation diagnostics in {log}")
    applied = {k: float(v) for k, v in re.findall(r"(@\S+\[delvto\])\s*=\s*(\S+)", text)}
    if applied != shifts:
        raise RuntimeError(f"check {len(applied)} of {len(shifts)} delvto overrides in {log}")
    time, samples = trace.read_raw(raw, stop)
    volts = add2.PVT[corner][0]
    edges = {n: trace.edges(time, w, volts/2) for n, w in samples.items()}
    raw.unlink()
    path.with_suffix(".json").write_text(json.dumps(edges, allow_nan=False))
    return edges


def cases():
    # Opposing data and timing shifts need both signs. A missing spine
    # collapses these rows to the corresponding data-only control.
    for c in SETTINGS:
        yield c, True, 0, 0, False
        yield c, False, 0, 0, False
        for mv in (25, -25):
            yield c, True, mv, -mv, False
            yield c, False, mv, 0, False
            if c == "tt":
                yield c, True, mv, 0, False
    for mv in (50, -50):
        yield "tt", True, mv, 0, False
        yield "tt", True, mv, -mv, False
        yield "tt", False, mv, 0, False
    for mv in (100, -100, 200):
        yield "tt", True, mv, 0, True
        yield "tt", False, mv, 0, True


def refined_cases():
    for assisted in (True, False):
        yield "tt", assisted, 0, 0, False
        yield "tt", assisted, 50, -50 if assisted else 0, False
        yield "tt", assisted, 100, 0, True


def label(case, fine=False):
    corner, assisted, data, clock, split = case
    style = "split" if split else "all"
    name = f"{corner}_{'on' if assisted else 'off'}_{style}_{data}_{clock}"
    return "fine_" + name if fine else name


def run_case(case, fine=False):
    c, a, d, h, s = case
    key = label(case, fine)
    print(key, flush=True)
    return run_sim(c, key, WORDS, a, d, h, s, fine)


def checked(case, traces):
    """Validate every event before matching corresponding launches across runs."""
    c, assisted, _, _, _ = case
    p = SETTINGS[c]
    roots = [500 + i*p["period"] for i in range(len(WORDS))]
    taps = ["clk", *TAPS] if assisted else []
    expected = [add2.expected(w, LINKS) for w in WORDS]
    pins = [n for out in expected[0] for n in add2.rails(out)] + taps
    if set(pins) != set(traces):
        raise ValueError(f"unexpected trace inventory for {label(case)}")
    problems = []
    pulses = {}
    for pin in pins:
        data = traces[pin]
        if len({len(data[k]) for k in ("rise_ps", "fall_ps", "peak_v")}) != 1:
            problems.append(f"{pin} incomplete pulse")
            continue
        for i, (start, end, high) in enumerate(zip(data["rise_ps"], data["fall_ps"], data["peak_v"])):
            if not 0 < start < end or (i and start <= data["fall_ps"][i-1]):
                problems.append(f"{pin} bad edge order at pulse {i}")
            if high < 0.9 * add2.PVT[c][0]:
                problems.append(f"{pin} peak {high} V at pulse {i}")
    if problems:
        return pulses, problems
    previous = None
    for pin in taps:
        marks = traces[pin]["rise_ps"]
        if len(marks) != len(roots):
            problems.append(f"{pin} has {len(marks)} rises")
        elif pin == "clk":
            if marks != roots:
                raise ValueError("incorrect clock stimulus")
        else:
            if any(not 0 < b-a < p["period"] for a, b in zip(previous, marks)):
                problems.append(f"{pin} wrong tap order")
        previous = marks
    for key in expected[0]:
        events = trace.events(add2.rails(key), traces)
        pulses[key] = events
        if len(events) != len(roots):
            problems.append(f"{key} has {len(events)} events")
            continue
        for i, (t, width, value) in enumerate(events):
            if i and events[i-1][0] + events[i-1][1] >= t:
                problems.append(f"{key} overlaps at launch {i}")
            if value != expected[i][key]:
                problems.append(f"{key} wrong rail at launch {i}")
            if key in add2.INPUTS and (t != roots[i]+p["delay"] or width != p["width"]):
                raise ValueError("incorrect data stimulus")
    if not problems:
        for stage in STAGES:
            for out, op, *ins in stage:
                for i, (t, _, value) in enumerate(pulses[out]):
                    starts = [pulses[k][i][0] for k in ins
                              if op != "smaj" or expected[i][k] == value]
                    # The majority rail needs any two agreeing inputs.
                    trigger = sorted(starts)[1] if op == "smaj" else max(starts)
                    if not 0 < t-trigger < p["period"]:
                        problems.append(f"{out} wrong wave at launch {i}")
    return pulses, problems


def span(values):
    return [round(min(values), 3), round(max(values), 3)]


def eye(pulses, refs):
    rises, falls = [], []
    for key in add2.OUTPUTS:
        for (time, width, _), ref in zip(pulses[key], refs, strict=True):
            rises.append(time-ref)
            falls.append(time+width-ref)
    return [round(max(rises), 3), round(min(falls), 3)]


def sample(pulses, refs, nominal, nominal_refs):
    """Use one offset from nominal launch or f9 for every perturbed wave."""
    window = eye(pulses, refs)
    at = round(sum(eye(nominal, nominal_refs)) / 2, 3)
    margin = round(min(at-window[0], window[1]-at), 3)
    misses = []
    for i, ref in enumerate(refs):
        for key in add2.OUTPUTS:
            rise, width, _ = pulses[key][i]
            if not rise < ref+at < rise+width:
                misses.append([i, key])
    return dict(window_ps=window, sample_ps=at, margin_ps=margin,
                missed_bits=len(misses), first_miss=misses[0] if misses else None)


def relay_delays(pulses):
    """Retain intermediate delays even if the final XOR loses a pulse."""
    delays = []
    for stage in STAGES[1:1+LINKS]:
        for out, _, src in stage:
            inputs, outputs = pulses.get(src, []), pulses.get(out, [])
            if len(inputs) != len(WORDS) or len(outputs) != len(WORDS):
                return []
            for (a, _, x), (b, _, y) in zip(inputs, outputs):
                if b <= a or x != y:
                    return []
                delays.append(b-a)
    return delays


def analyze(case, traces, base):
    c, assisted, data_mv, clock_mv, split = case
    p = SETTINGS[c]
    roots = [500 + i*p["period"] for i in range(len(WORDS))]
    inputs = [t+p["delay"] for t in roots]
    nominal, bad = checked((c, assisted, 0, 0, False), base)
    if bad:
        raise ValueError(f"{c} invalid reference: {bad}")
    pulses, failures = checked(case, traces)
    result = dict(corner=c, assisted=assisted, data_mv=data_mv, clock_mv=clock_mv, split=split,
                  failures=failures)
    delays = relay_delays(pulses)
    if delays:
        result["relay_delay_ps"] = span(delays)
        result["relay_change_pct"] = span([100*(dt/ref-1) for dt, ref in
                                           zip(delays, relay_delays(nominal), strict=True)])
    if all(len(pulses.get(k, [])) == len(WORDS) for k in ("prop", "cin")):
        pairs = list(zip(pulses["prop"], pulses["cin"], strict=True))
        result["prop_cin_skew_ps"] = span([u-t for (t, _, _), (u, _, _) in pairs])
        result["prop_cin_overlap_ps"] = span([min(t+w, u+v)-max(t, u)
                                              for (t, w, _), (u, v, _) in pairs])
    if failures:
        return result
    result["root"] = sample(pulses, roots, nominal, roots)
    result["next_half_adder_overlap_ps"] = add2.overlap({"edges": traces})

    def change(key, refs):
        return [t-ref for (t, _, _), ref in zip(pulses[key], refs, strict=True)]

    old = {k: [t for t, _, _ in v] for k, v in nominal.items()}
    delta = [dt for key in add2.OUTPUTS for dt in change(key, old[key])]
    result["output_shift_ps"] = span(delta)
    result["data_delay_ps"] = span([t for key in add2.OUTPUTS for t in change(key, inputs)])
    result["data_change_pct"] = span([100*dt/(t-start) for key in add2.OUTPUTS
                                     for dt, t, start in zip(change(key, old[key]), old[key], inputs)])
    if assisted:
        taps = traces[TAPS[-1]]["rise_ps"]
        ref = base[TAPS[-1]]["rise_ps"]
        result["tap"] = sample(pulses, taps, nominal, ref)
        result["tap_shift_ps"] = span([t-r for t, r in zip(taps, ref)])
        result["spine_delay_ps"] = span([t-r for t, r in zip(taps, traces["f0"]["rise_ps"])])
        result["spine_change_pct"] = span([100*((t-s)/(r-u)-1) for t, s, r, u in
            zip(taps, traces["f0"]["rise_ps"], ref, base["f0"]["rise_ps"])])
    return result


def report(selection, measurements, version, fine=False):
    """Rebuild trial summaries from measured crossings without running SPICE."""
    sources = ["and.spice", "cells/dual.spice", "pulses/chain.spice", "models.sha256",
               "arithmetic/add2.py", "pulses/chain.py", "sweep.py", "tile/shared.py",
               "tile/trace.py", "stress/run.py"]
    summary = {
        "ngspice": version, "model_revision": sweep.REV,
        "source_sha256": {p: sha256((SURF/p).read_bytes()).hexdigest() for p in sources},
        "links": LINKS, "words": WORDS,
        "settings": {"tt": dict(SETTINGS["tt"], step=SETTINGS["tt"]["step"]/2)} if fine else SETTINGS,
        "pvt": {c: list(add2.PVT[c]) for c in SETTINGS}, "trials": {},
    }
    for case in selection:
        c, a, d, h, s = case
        name = label(case, fine)
        body, _, shifts = deck(c, name, WORDS, a, d, h, s, fine)
        nominal = measurements[label((c, a, 0, 0, False), fine)]
        row = analyze(case, measurements[name], nominal)
        row["deck_sha256"] = sha256(body.encode()).hexdigest()
        row["trace_sha256"] = sha256(json.dumps(measurements[name], sort_keys=True).encode()).hexdigest()
        row["devices_shifted"] = len(shifts)
        summary["trials"][name] = row
    return summary


def save(selection, measurements, quick, fine=False):
    version = subprocess.check_output(["ngspice", "-v"], text=True)
    tool = next(line.split()[1] for line in version.splitlines() if "ngspice-" in line)
    summary = report(selection, measurements, tool, fine)
    for name, row in summary["trials"].items():
        if sha256((BUILD / f"{name}.sp").read_bytes()).hexdigest() != row["deck_sha256"]:
            raise ValueError(f"deck changed for {name}")
    prefix = "quick_" if quick else "fine_" if fine else ""
    events = BUILD / f"{prefix}edges.json"
    # One line per node keeps a waveform easy to find without printing
    # each crossing on a line of its own.
    rows = []
    for key, nodes in measurements.items():
        pins = [f'    "{pin}": {json.dumps(data, allow_nan=False)}'
                for pin, data in sorted(nodes.items())]
        rows.append('  "' + key + '": {\n' + ',\n'.join(pins) + '\n  }')
    events.write_text('{\n' + ',\n'.join(rows) + '\n}\n')
    path = BUILD / ("quick.json" if quick else f"{prefix}results.json")
    path.write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n")
    print(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--quick", action="store_true",
                      help="simulate the assisted TT reference and one opposing shift")
    mode.add_argument("--fine", action="store_true",
                      help="repeat TT nominal, +50 mV and split controls with a 2 ps maximum step")
    args = parser.parse_args()
    selection = list(refined_cases() if args.fine else cases())
    if args.quick:
        selection = [selection[0], selection[2]]
    sweep.fetch_models()
    for c in sorted({case[0] for case in selection}):
        shared.stage(BUILD / c, c)
    measurements = {label(case, args.fine): run_case(case, args.fine) for case in selection}
    save(selection, measurements, args.quick, args.fine)


if __name__ == "__main__":
    main()
