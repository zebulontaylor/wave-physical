"""Exercise one GasP timing chain and a dual-rail adder in the same transient."""

import argparse
from bisect import bisect_left, bisect_right
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing import sweep
from surfing.arithmetic import add2
from surfing.gasp.chain import chain
from surfing.stress.run import overrides
from surfing.tile import shared, trace

BUILD = sweep.BUILD / "gasp"
LINKS = 7
SETTINGS = {
    "tt": (550, 130, 30, 180, 4),
    "ff": (360, 80, 20, 120, 3),
    "ss": (1600, 390, 90, 500, 8),
}
# Preserve the first rejection in each counterexample. A change in outcome
# needs review even if every final receiver happens to hold the right value.
REJECTED = {
    "tt_ports1": "q0: invalid level", "tt_off": "r6_1: runt",
    "tt_matched_-25": "q1: invalid level", "tt_guard_fine": "q1: invalid level",
    "tt_short": "no common result window", "tt_release_3950": "fp8 has 4 pulses",
    "ss_ports1": "q0: wrong change", "ss_stress_-25": "q0: invalid level",
    "ss_off": "r6_1: runt", "ss_matched": "q0: wrong change",
    "ss_matched_-25": "q0: wrong change", "ss_matched_0": "q0: wrong change",
    "ss_matched_25": "q1: invalid level", "ss_clocked_25": "f0: runt",
    "ss_peak_fine": "f0: runt",
}


def check_outcome(row):
    name = row["case"]["name"]
    expected = REJECTED.get(name)
    if expected is None and "failure" in row:
        raise ValueError(f"{name} failed: {row['failure']}")
    if expected is not None and not row.get("failure", "").startswith(expected):
        raise ValueError(f"{name} should be rejected for {expected}")


def cases():
    for corner, (period, delay, delta, width, step) in SETTINGS.items():
        base = dict(corner=corner, period=period, links=LINKS, step=step, shared=True, extra=5)
        ports = dict(base, delay=0, width=0, boundary=True,
                     period={"tt": 650, "ff": 425, "ss": 1950}[corner])
        yield dict(ports, name=f"{corner}_ports", words=add2.WORDS)
        yield dict(ports, name=f"{corner}_ports1", words=add2.WORDS, extra=1, period=period)
        for mv in (-25, 25):
            yield dict(ports, name=f"{corner}_stress_{mv}", words=add2.WORDS[:5], mv=mv)
        pair = dict(base, words=[7]*4, shifts=[0, -delta, delta, 0], delay=delay, width=width)
        yield dict(pair, name=f"{corner}_pair")
        yield dict(pair, name=f"{corner}_off", assisted=False)
        matched = dict(ports, period=period, extra=1, matched=True)
        yield dict(matched, name=f"{corner}_matched", words=add2.WORDS)
        yield dict(pair, name=f"{corner}_matched_pair", extra=1, matched=True)
        yield dict(pair, name=f"{corner}_light_off", extra=1, assisted=False)
        for mv in (-25, 0, 25):
            yield dict(matched, name=f"{corner}_matched_{mv}", words=add2.WORDS[:5],
                       mv=mv, energy=True)
            yield dict(ports, name=f"{corner}_clocked_{mv}", words=add2.WORDS[:5], mv=mv,
                       period=period, extra=1, tap_options={"wn": 1.4}, energy=True)
        if corner == "ss":
            yield dict(ports, name="ss_peak_fine", words=add2.WORDS[:5], mv=25,
                       period=period, extra=1, step=2, tap_options={"wn": 1.4}, energy=True)
        if corner == "tt":
            yield dict(matched, name="tt_guard_fine", words=add2.WORDS[:5], mv=-25,
                       step=1, energy=True)
            yield dict(pair, name="tt_light", extra=1)
            yield dict(pair, name="tt_fine", step=2)
            yield dict(ports, name="tt_short", period=420, words=add2.WORDS[:5])
            # Hold the same drain closed until one or more requests queue.
            for release in (100, 2320, 3950):
                yield dict(ports, name=f"tt_release_{release}", release=release,
                           words=add2.WORDS[:5])


def shifts(mv, depth, clocked=False):
    """Apply opposing threshold shifts to the evaluation stacks and the forward path."""
    values = overrides(mv, 0, False)
    if clocked:
        for j in range(depth+2):
            for inv in (f"fneg{j}", f"fclk{j+1}"):
                for device, sign in (("n", -1), ("p", 1)):
                    values[f"@m.x{inv}.x{device}.mfet[delvto]"] = sign*mv/1000
        return values
    for j in range(depth):
        for device, sign in (("n1", -1), ("n2", -1), ("send", 1)):
            values[f"@m.xf{j}.x{device}.mfet[delvto]"] = sign*mv/1000
    return values


def deck(case):
    """Keep the same adder, boundary circuits and stimuli as the clocked control."""
    args = case.copy()
    mv = args.pop("mv", 0)
    energy = args.pop("energy", False)
    matched = args.pop("matched", False)
    release = args.pop("release", None)
    body, stop = add2.deck(**args)
    # Leave a fractional final step to avoid a vanishing step after a
    # simulator breakpoint at exactly the requested end of the trace.
    body = body.replace(f"p {stop}p 0 ", f"p {stop + .375}p 0 ")
    stop += .375
    if energy:
        body = body.replace(".control", ".save i(vdd)\n.control")
    values = {}
    clocked = "tap_options" in args
    if args.get("assisted", True) and not clocked:
        ports = args.get("boundary", False)
        loads = ([len(add2.INPUTS)] if ports else []) + list(map(len, add2.stages(LINKS)))
        depth = len(loads)
        original = add2.spine(depth, loads=loads, short=ports)
        if body.count(original) != 1:
            raise ValueError("could not identify the original timing spine")
        body = body.replace(original, chain(depth, loads, reset="clear"))
        body = body.replace("pulses/chain.spice", "gasp/gasp.spice")
        if matched:
            # Keep full drive on the four transmitters. The lighter logic
            # taps need less gate capacitance on the NAND's firing node.
            cell = (HERE / "gasp.spice").read_text()
            start = cell.index(".subckt gasp ")
            variant = cell[start:cell.index(".ends", start)+5]
            variant = variant.replace(".subckt gasp ", ".subckt relay_tap ")
            if variant.count("wn=2.9") != 1:
                raise ValueError("expected one full-size tap driver")
            variant = variant.replace("wn=2.9", "wn=1.4")
            body = body.replace(" vdd gasp\n", " vdd relay_tap\n")
            if ports:
                body = body.replace(" vdd relay_tap\n", " vdd gasp\n", 1)
            body = body.replace("Vdd vdd 0 ", variant+"\nVdd vdd 0 ")
        probes = [f".save v(fp{j})" for j in range(depth+1)]
        if not ports:
            vdd = add2.PVT[args["corner"]][0]
            probes.append(f"Vclear clear 0 PWL(0 {vdd} 100p {vdd} 130p 0)")
        if release is not None:
            drain = f"Xfdrain fp{depth} vdd drain"
            if body.count(drain) != 1:
                raise ValueError("missing timing drain")
            body = body.replace(drain, f"""Xsi1 fp{depth} sink vdd inv wn=1
Xsi2 sink clear_req vdd inv wn=0.65
Xdone fp{depth} clear_req discharge ndev w=1.2
Xenable discharge ready 0 ndev w=4
Vready ready 0 PWL(0 0 {release-15}p 0 {release+15}p 1.8)""")
        body = body.replace(".control", "\n".join(probes) + "\n.control")
    if mv:
        depth = len(add2.stages(LINKS)) + int(args.get("boundary", False))
        values = shifts(mv, depth, clocked)
        commands = "".join(f"alter {k} = {v}\nprint {k}\n" for k, v in values.items())
        body = body.replace("\ntran ", f"\n{commands}tran ")
    return body, stop, values


def timing(report, time, signals):
    """Check every link, including the final acknowledgement and the return to idle."""
    count = len(report["source"]["words"])
    edges = report["edges"]
    taps = report["pins"]["taps"]
    links = [f"fp{i}" for i in range(len(taps)+1)]
    vdd = add2.PVT[report["deck_args"]["corner"]][0]
    rises, widths, gaps, levels = {}, {}, [], []
    for node in ["clk", *links, *taps]:
        events = add2.events(report, [node])
        if len(events) != count:
            raise ValueError(f"{node} has {len(events)} pulses, expected {count}")
        signal = signals[node]
        if max(signal[0], signal[-1]) > .1*vdd:
            raise ValueError(f"{node} did not reset or drain")
        rises[node] = edges[node]["rise_ps"]
        widths[node] = [stop-start for start, stop, _ in events]
        for j, (start, stop, _) in enumerate(events):
            lo, hi = bisect_left(time, start), bisect_right(time, stop)
            peak = max(signal[lo:hi], default=0)
            levels.append(peak)
            if peak < .9*vdd:
                raise ValueError(f"{node} runt at launch {j}, peak {peak:.3f} V")
            if j:
                last = events[j-1][1]
                gap = signal[bisect_right(time, last):lo]
                if not gap or min(gap) >= .1*vdd:
                    raise ValueError(f"{node} did not return low before launch {j}")
                if node in taps:
                    gaps.append(start-last)
    def differences(left, right):
        values = [y-x for a, b in zip(left, right, strict=True)
                  for x, y in zip(rises[a], rises[b], strict=True)]
        if min(values) <= 0:
            raise ValueError("noncausal event")
        return [round(min(values), 3), round(max(values), 3)]
    hop = differences(taps[:-1], taps[1:])
    advance = differences(["clk"]+links[:-1], links)
    # State transfer and acknowledgement proceed in parallel. A negative
    # refill margin means an incoming request saw a busy destination.
    differences(links[:-1], taps)
    acknowledgements, margins = [], []
    for prev, nxt in zip(links, links[1:]):
        prev_falls = edges[prev]["fall_ps"]
        next_falls = edges[nxt]["fall_ps"]
        acknowledgements.extend(t-r for t, r in zip(prev_falls, rises[nxt], strict=True))
        margins.extend(t-f for t, f in zip(rises[prev][1:], next_falls[:-1], strict=True))
        if any(t <= f for t, f in zip(rises[nxt][1:], next_falls[:-1], strict=True)):
            raise ValueError(f"refilled {nxt} before it was empty")
    widths = [w for x in taps for w in widths[x]]
    return dict(taps=len(taps), hop_ps=hop, state_advance_ps=advance,
                earliest_refill_ps=round(min(margins), 3),
                ack_after_fill_ps=[round(min(acknowledgements), 3), round(max(acknowledgements), 3)],
                first_ps=differences(["clk"], taps[:1]), last_ps=differences(["clk"], taps[-1:]),
                fast_width_ps=[round(min(widths), 3), round(max(widths), 3)],
                low_gap_ps=round(min(gaps), 3), min_peak_v=round(min(levels), 4))


def phases(report):
    """Relative phase at every level for the early and late copy of one word."""
    rows = []
    for j, stage in enumerate(add2.stages(LINKS)):
        taps = report["edges"][f"f{j}"]["rise_ps"]
        row = {}
        for name, *_ in stage:
            events = add2.events(report, add2.rails(name))
            row[name] = [round(events[k][0]-taps[k], 3) for k in (1, 2)]
        rows.append(row)
    return rows


def readback(case, time, signals, offset=0):
    """Decode Q and bound the all-bits-valid interval around each fixed read."""
    vdd = add2.PVT[case["corner"]][0]
    data = [signals[f"q{j}"] for j in range(3)]
    reads = []
    for j in range(len(case["words"])):
        target = 500 + (j+2)*case["period"] + offset
        k = bisect_left(time, target)
        lo, hi = 0, len(time)-1
        word = 0
        for bit, voltages in enumerate(data):
            if min(voltages[k-1:k+1]) >= .9*vdd:
                word |= 1 << bit
                valid = lambda v: v >= .9*vdd
            elif max(voltages[k-1:k+1]) <= .1*vdd:
                valid = lambda v: v <= .1*vdd
            else:
                word = None
                break
            left, right = k-1, k
            while left > lo and valid(voltages[left-1]):
                left -= 1
            while right < hi and valid(voltages[right+1]):
                right += 1
            lo, hi = left, right
        span = [round(time[lo], 4), round(time[hi], 4)] if word is not None else None
        reads.append(dict(read_ps=target, word=word, stable_ps=span))
    return reads


def bad_samples(case, time, signals):
    """Keep the first bad stored level bracketing each ±20 ps read aperture."""
    vdd = add2.PVT[case["corner"]][0]
    bad = []
    for j, word in enumerate(case["words"]):
        read = 500+(j+2)*case["period"]
        want = (word & 3) + (word >> 2)
        for bit in range(3):
            pin = f"q{bit}"
            high = (want >> bit) & 1
            for k in range(bisect_right(time, read-20)-1, bisect_left(time, read+20)+1):
                volts = signals[pin][k]
                if (volts if high else vdd-volts) < .9*vdd:
                    bad.append(dict(launch=j, pin=pin, want=high, read_ps=read,
                                    at_ps=round(time[k], 4), v=round(volts, 5)))
                    break
    return bad


def capture(case, time, signals, outputs):
    """Find the observed 10/90% Q interval for each sum independently of the read time."""
    vdd = add2.PVT[case["corner"]][0]
    starts = [0.] * len(outputs)
    ends = [time[-1]] * len(outputs)
    for bit in range(3):
        pin = f"q{bit}"
        values = signals[pin]
        # Keep sample indices here. Rounding an interpolated crossing to
        # 0.1 fs can put it on the neighboring sample at a sweep breakpoint.
        crossings = [[i for i in range(1, len(values))
                      if (values[i-1] < level) != (values[i] < level)]
                     for level in (.1*vdd, .5*vdd, .9*vdd)]
        state, old = 0, 0
        for j, row in enumerate(outputs):
            want = row["word"] >> bit & 1
            if want == state:
                continue
            if not all(crossings):
                raise ValueError(f"{pin}: missing transition at launch {j}")
            enter, cross, leave = (event.pop(0) for event in crossings)
            if not want:
                enter, leave = leave, enter
            if not (old < enter <= cross <= leave and row["rise_ps"][bit] < time[cross-1]):
                raise ValueError(f"{pin}: noncausal transition at {time[cross]}")
            # Keep only sampled plateaus outside the two bounding transitions.
            starts[j] = max(starts[j], time[leave])
            if j:
                ends[j-1] = min(ends[j-1], time[enter-1])
            state, old = want, leave
        if any(crossings):
            raise ValueError(f"{pin}: unexpected receiver transition")
    for j in range(1, len(outputs)):
        starts[j] = max(starts[j], starts[j-1])
        ends[-j-1] = min(ends[-j-1], ends[-j])
    intervals = []
    for j, (row, start, end) in enumerate(zip(outputs, starts, ends, strict=True)):
        for bit in range(3):
            samples = signals[f"q{bit}"][bisect_left(time, start):bisect_right(time, end)]
            high = row["word"] >> bit & 1
            if not samples or (min(samples) if high else vdd-max(samples)) < .9*vdd:
                raise ValueError(f"{case['name']}: q{bit} launch {j} invalid at {start}..{end} ps, wanted {high}")
        root = 500 + j*case["period"]
        intervals.append([round(start-root, 4), round(end-root, 4)])
    return intervals


def simulate(case, saved=False):
    name = case["name"]
    body, stop, values = deck(case)
    path = BUILD / name
    log = path.with_suffix(".log")
    raw = path.with_suffix(".raw")
    src = path.with_suffix(".sp")
    if not saved:
        src.write_text(body)
        raw.unlink(missing_ok=True)
        subprocess.run(["ngspice", "-n", "-b", src.name, "-o", log.name], cwd=BUILD,
                       stdout=subprocess.DEVNULL, check=True,
                       env={**os.environ, "OPENBLAS_NUM_THREADS":"1", "OMP_NUM_THREADS":"1"})
    if src.read_text() != body:
        raise ValueError(f"stale deck at {src}")
    text = log.read_text()
    if any(s in text.lower() for s in ("warning", "error", "aborted")):
        raise RuntimeError(f"check simulation diagnostics in {log}")
    applied = {k: float(v) for k, v in re.findall(r"(@\S+\[delvto\])\s*=\s*(\S+)", text)}
    if applied != values:
        raise RuntimeError(f"incorrect delvto overrides in {log}")
    time, signals = trace.read_raw(raw, stop)
    args = {k: v for k, v in case.items() if k not in ("mv", "release", "matched", "energy")}
    record = dict(case=case, deck_sha256=sha256(body.encode()).hexdigest(),
                  samples_sha256=trace.payload_sha256(raw), altered=len(values))
    if case.get("energy"):
        vdd = add2.PVT[case["corner"]][0]
        current = signals.pop("i(vdd)")
        # Integrate from startup through drain with the same endpoints for both chains.
        energy = -vdd * sum((t1-t0)*(i0+i1)/2 for t0, t1, i0, i1 in
                            zip(time, time[1:], current, current[1:]))
        record.update(stop_ps=stop, supply_energy_pj=round(energy, 6))
    report = add2.trace(args, time, signals)
    if report["pins"]["taps"]:
        taps = report["pins"]["taps"]
        record["tap_rises_ps"] = [report["edges"][tap]["rise_ps"] for tap in taps]
        vdd = add2.PVT[case["corner"]][0]
        record["tap_peaks_v"] = [trace.edges(time, signals[tap], vdd/2)["peak_v"]
                                 for tap in taps]
        if "tap_options" not in case:
            record["state_rises_ps"] = [report["edges"][f"fp{j}"]["rise_ps"]
                                        for j in range(len(taps)+1)]
            record["state_falls_ps"] = [report["edges"][f"fp{j}"]["fall_ps"]
                                        for j in range(len(taps)+1)]
    if case.get("boundary"):
        record["q_edges"] = {key: report["edges"][key] for key in report["pins"]["q"]}
        record["q_reads"] = readback(case, time, signals)
    try:
        if "state_rises_ps" in record:
            record["timing"] = timing(report, time, signals)
        record["adder"] = add2.measure(report, time, signals)
        if "shifts" in case and report["pins"]["taps"]:
            record["phase_ps"] = phases(report)
    except ValueError as error:
        record["failure"] = str(error)
        record["outputs"] = {rail: report["edges"][rail] for bit in add2.OUTPUTS
                             for rail in add2.rails(bit)}
        if case.get("boundary"):
            record["bad_samples"] = bad_samples(case, time, signals)
    if case.get("boundary") and ("adder" in record or record["failure"].startswith(("q", "f0: runt"))):
        outputs = add2.vectors(report)["outputs"]
        record["output_events"] = outputs
        record["q_intervals_ps"] = capture(case, time, signals, outputs)
        if case.get("matched") or case.get("energy"):
            # A second observation of these same waveforms. No added clock
            # buffer, capture flop or change to the launch schedule.
            record["q_later"] = readback(case, time, signals, case["period"]/4)
    return record


def prepare(corner, saved):
    """Never overwrite the existing model cards when rechecking a trace."""
    dest = BUILD / corner
    if not saved:
        shared.stage(dest, corner)
        return
    with TemporaryDirectory(dir=BUILD) as work:
        shared.stage(work, corner)
        for card in ("models.spice", "and.spice"):
            if (Path(work) / card).read_bytes() != (dest / card).read_bytes():
                raise ValueError(f"stale {card} in {dest}")


def apertures(rows):
    """Intersect observed Q plateaus across launches and both signed shifts."""
    results = {row["case"]["name"]: row for row in rows}
    table = {}
    for corner in SETTINGS:
        for kind in ("clocked", "matched", "stress"):
            trials = [f"{kind}_{mv}" for mv in (-25, 0, 25)]
            if kind == "stress":
                trials[1] = "ports"
            names = [f"{corner}_{t}" for t in trials]
            selected = [results[name] for name in names]
            period, = {r["case"]["period"] for r in selected}
            intervals = [pair for r in selected for pair in r["q_intervals_ps"]]
            starts, stops = zip(*intervals)
            lo, hi = max(starts), min(stops)
            table[f"{corner}_{kind}"] = dict(names=names, period_ps=period,
                                            common_ps=[lo, hi], read_ps=2*period,
                                            guarded_ps=[round(lo+20, 4), round(hi-20, 4)])
    return table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", nargs="+", help="simulate only selected cases")
    parser.add_argument("--saved", action="store_true", help="recheck existing transients")
    options = parser.parse_args()
    selected = [c for c in cases() if not options.name or c["name"] in options.name]
    missing = set(options.name or ()) - {c["name"] for c in selected}
    if missing:
        parser.error(f"unknown cases {sorted(missing)}")
    sweep.fetch_models()
    for corner in sorted({c["corner"] for c in selected}):
        prepare(corner, options.saved)
    results = []
    for case in selected:
        row = simulate(case, options.saved)
        print(case["name"], row.get("failure", "pass"), flush=True)
        check_outcome(row)
        results.append(row)
    if not options.name:
        output = add2.evidence(results)
        output["capture"] = apertures(results)
        for key in ("gasp/run.py", "gasp/chain.py", "gasp/gasp.spice", "stress/run.py"):
            output["source_sha256"][key] = sha256((SURF / key).read_bytes()).hexdigest()
        add2.write_json(BUILD / "results.json", output)


if __name__ == "__main__":
    main()
