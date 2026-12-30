"""Audit complete pulses, held inputs and phase-dependent receiver reads."""

from bisect import bisect_left, bisect_right
from hashlib import sha256
import re

from surfing.compact_rc.measure import guards
from surfing.extracted.check import audit, gate_inputs, reads, tx_holds
from surfing.extracted.prefix import read_prefix
from surfing.sync.check import slews
from surfing.tile.measure import check_q, expected, overlap, span, transactions
from surfing.tile.run import graph, rail
from surfing.tile.trace import edges, events, payload_sha256, read_raw


def level_peaks(d, signals):
    """The zero word selects each false rail. Later words can increase these peaks."""
    levels = []
    for i, pins in enumerate(d["pins"]["leaves"]):
        ids = d["graph"]["inputs"] if not i else [int(pin[1:]) for pin in pins]

        def summary(names):
            pairs = [(max(signals[pin]), pin) for pin in names]
            peak, weakest = min(pairs)
            return dict(pins=len(pairs), weakest=weakest, minimum_v=round(peak, 5),
                        below_90=sum(v < .9*d["supply_v"] for v, _ in pairs))

        levels.append(dict(level=i, fast=summary(pins), false=summary(f"n{j}" for j in ids)))
    return levels


def launch(d, time, signals, roots):
    """Use D at the transistor pin, after the wire. Require stability at 10% launch."""
    vdd = d["supply_v"]
    src = d["source"]
    failures, margins, widths, delays = {}, [], [], []
    nominal = d["annotation"].get("ideal")
    mapping = d.get("tx_bits", range(len(d["groups"])))
    data = []
    for i, (ids, bit) in enumerate(zip(d["groups"], mapping, strict=True)):
        pin = f"d{bit}" if nominal else f"pin_xtx{i}_d"
        data.append(pin)
        fast = f"f{ids[0]}"
        expected = [w >> bit & 1 for w in src["words"]]
        ports = time, signals[pin], signals[fast]
        pair = guards(*ports, expected, roots, src["period_ps"], vdd)
        if pair is None:
            failures[pin] = "ambiguous D or launch crossings"
            continue
        pulse = edges(time, signals[fast], .1*vdd)
        miss = tx_holds(time, signals[pin], pulse, expected, vdd)
        if miss is not None:
            failures[pin] = f"D outside valid band at launch {miss}"
        margins.extend(pair)
        if any(min(g) < 0 for g in pair):
            failures[pin] = "D crosses inside launch"
        for rise, fall, root in zip(pulse["rise_ps"], pulse["fall_ps"], roots, strict=True):
            widths.append(fall-rise)
            delays.append(rise-root)

    def slew(names):
        values = []
        bad = []
        for pin in names:
            try:
                values.extend(slews(time, signals[pin], vdd))
            except ValueError:
                bad.append(pin)
        return dict(range_ps=span(values) if values else None, unpaired=bad)

    return dict(transmitters=len(data), changes=len(margins), failures=failures,
                min_hold_ps=min((x for x, _ in margins), default=None),
                min_setup_ps=min((x for _, x in margins), default=None),
                launch_10pct_delay_ps=span(delays) if delays else None,
                launch_10pct_width_ps=span(widths) if widths else None,
                slew_20_80=dict(data=slew(data), clock=slew(d["roots"]),
                                launch=slew(d["pins"]["leaves"][0])))


def pulse_quality(d, time, signals):
    """Keep the weakest peak and worst inter-pulse reset at each class of pins."""
    pins, graph = d["pins"], d["graph"]
    count = len(d["source"]["words"])
    half = d["supply_v"]/2
    families = dict(taps=[[p] for bank in pins["spines"] for p in bank],
                    timing=[[p] for bank in pins["leaves"] for p in bank],
                    transmitters=[rail(i) for i in graph["inputs"]],
                    gates=[rail(n["id"]) for n in graph["nodes"]])
    if not d["annotation"].get("ideal"):
        families["logic_inputs"] = [pair for n in graph["nodes"] for _, pair in gate_inputs(n)]
        families["receiver_inputs"] = [[f"pin_xrx{i}_{s}" for s in ("one", "zero")]
                                       for i in range(len(pins["q"]))]
    report = {}
    for family, groups in families.items():
        peaks, lows, durations = [], [], []
        observed = bad_count = 0
        for group in groups:
            pulses = []
            for pin in group:
                e = edges(time, signals[pin], half)
                for a, b, high in zip(e["rise_ps"], e["fall_ps"], e["peak_v"]):
                    pulses.append((a, b, high, pin))
                observed += len(e["rise_ps"])
            if len(pulses) != count:
                bad_count += 1
                continue
            prev = None
            for j, (a, b, high, pin) in enumerate(sorted(pulses)):
                peaks.append((high, pin, j))
                durations.append(b-a)
                if prev is not None:
                    left, right = bisect_right(time, prev), bisect_left(time, a)
                    low = min((max(signals[p][k] for p in group) for k in range(left, right)),
                              default=half)
                    lows.append((low, pin, j))
                prev = b

        def witness(item):
            if item is None:
                return None
            volts, pin, j = item
            return dict(volts=round(volts, 5), pin=pin, pulse_index=j)

        report[family] = dict(groups=len(groups), observed_rises=observed,
                              expected_rises=count*len(groups), incomplete_groups=bad_count,
                              min_peak=witness(min(peaks, default=None)),
                              max_reset=witness(max(lows, default=None)),
                              width_ps=span(durations) if durations else None)
    return report


def half_supply_overlap(d, time, signals):
    """Measure simultaneous words independently of the stricter peak checks."""
    graph, words = d["graph"], d["source"]["words"]
    truth = [expected(graph, w) for w in words]
    data = {}
    for i, bits in enumerate(zip(*truth, strict=True)):
        pair = rail(i)
        traces = {p:edges(time, signals[p], d["supply_v"]/2) for p in pair}
        try:
            data[i] = events(pair, traces)
        except ValueError:
            return dict(incomplete_pair=i)
        if tuple(b for _, _, b in data[i]) != bits:
            return dict(wrong_pair=i)
    inputs = transactions(graph["inputs"], data, len(words))
    products = transactions([n["id"] for n in graph["nodes"] if n["level"] == 1],
                            data, len(words))
    outputs = transactions(graph["outputs"], data, len(words))
    return dict(ordered_driver_pulses=len(data)*len(words),
                tx=overlap(graph, inputs, outputs, data),
                products=overlap(graph, products, outputs, data))


def common_reads(time, signals, pins, expected, roots, vdd):
    """Intersect simultaneous 10/90% sample bands at every launch-relative delay."""
    common = [(0, time[-1]-roots[-1])]
    for root, word in zip(roots, expected, strict=True):
        runs, begin = [], None
        for j in range(len(time)):
            valid = all((signals[pin][j] >= .9*vdd if word >> k & 1
                         else signals[pin][j] <= .1*vdd) for k, pin in enumerate(pins))
            if valid and begin is None:
                begin = j
            if begin is not None and (not valid or j == len(time)-1):
                end = j if valid else j-1
                if begin < end:
                    runs.append((time[begin]-root, time[end]-root))
                begin = None
        common = [(max(a, c), min(b, e)) for a, b in common for c, e in runs
                  if max(a, c) < min(b, e)]
    return common


def tx_peaks(d, time, signals, roots):
    """Measure the first zero and all-ones launch between the actual launch edges."""
    low = .1*d["supply_v"]
    result = []
    for j, prefix in enumerate(("n", "t")):
        rows = []
        for group in d["groups"]:
            fast = f"f{group[0]}"
            mark = edges(time, signals[fast], low)
            starts = mark["rise_ps"]
            if len(starts) != len(roots):
                continue
            a = bisect_left(time, starts[j])
            b = bisect_right(time, starts[j+1]) if j+1 < len(starts) else len(time)
            fast_peak = max(signals[fast][a:b])
            for i in group:
                pin = f"{prefix}{i}"
                rows.append((max(signals[pin][a:b]), pin, fast, fast_peak))
        rows.sort()
        result.append(dict(launch=j, pairs=len(rows), below_half=sum(v < 5*low for v,*_ in rows),
                           below_90=sum(v < 9*low for v,*_ in rows), weakest=[
            dict(pin=pin, peak_v=round(peak, 5), launch_pin=fast, launch_peak_v=round(v, 5))
            for peak, pin, fast, v in rows[:4]]))
    return result


def phases(d, time, signals, roots):
    """Read all Q bits together. Count unknowns as failures at every tested phase."""
    src, vdd, pins = d["source"], d["supply_v"], d["pins"]
    expected = [graph.reference(d["name"], w) for w in src["words"]]
    rx = [rail(i) if d["annotation"].get("ideal") else
          [f"pin_xrx{j}_{side}" for side in ("one", "zero")]
          for j, i in enumerate(d["graph"]["outputs"])]
    traces = {pin:edges(time, signals[pin], vdd/2) for pin in
              [*pins["q"], *(p for pair in rx for p in pair)]}
    period = src["period_ps"]
    stop = src["stop_ps"]-roots[-1]
    tests = []
    common = common_reads(time, signals, pins["q"], expected, roots, vdd)
    centers = {round((a+b)/2, 3) for a, b in common}
    rounded = {round(t/10)*10+j for t in centers for j in (-20, 0, 20)}
    if "carry_read_ps" in d:
        rounded.update(d["carry_read_ps"]+j for j in (-20, 0, 20))
    for delay in sorted({2100, 2120, 2140, 2*period, 3*period-20, 3*period, 3*period+20,
                         period*5//2, period*7//2, stop-20, *centers, *rounded}):
        if not 0 < delay < stop:
            continue
        stamps = [round(r+delay, 3) for r in roots]
        rows = reads(time, signals, pins["q"], stamps, expected, vdd)
        trial = dict(delay_ps=delay, reads=rows, bad_bits=sum(r["bad_bits"] for r in rows))
        try:
            trial["windows"] = check_q(time, signals, traces, dict(pins, outputs=rx),
                                       expected, stamps, vdd)
        except (ValueError, IndexError) as err:
            trial["failure"] = str(err)
        tests.append(trial)
    good = [t for t in tests if t["bad_bits"] == 0 and "windows" in t]
    return tests, [t["delay_ps"] for t in good], [span(ab) for ab in common]


def window(time, signals, start_ps):
    """Discard supply startup samples without changing the absolute launch times."""
    if start_ps is None:
        return time, signals
    i = bisect_left(time, start_ps)
    if not time[0] <= start_ps <= time[-2]:
        raise ValueError("the audit must retain at least two samples")
    return time[i:], {pin: volts[i:] for pin, volts in signals.items()}


def report(d, dest, prefix=False, *, start_ps=None):
    """When the supply ramps, audit pulses and energy after startup, hashing the full trace."""
    if start_ps is not None and (prefix or not 0 <= start_ps < d["source"]["rise_ps"]):
        raise ValueError("a settled audit needs a complete trace and a start before launch")
    if (dest/"run.sp").read_text() != d["deck"]:
        raise ValueError("different deck")
    for name, text in d["cell_files"].items():
        if (dest/name).read_text() != text:
            raise ValueError(f"changed {name}")
    path = dest/"trace.raw"
    with path.open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    src, vdd = d["source"], d["supply_v"]
    result = dict(annotation=d["annotation"], source=src, data_offset_ps=d["data_offset_ps"],
                  ramp_ps=30, step_ps=d["step_ps"], corner=d["corner"], supply_v=vdd,
                  temperature_c=d["temperature_c"], ngspice=version,
                  deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                  includes_sha256={p.name:sha256(p.read_bytes()).hexdigest()
                                   for p in sorted(dest.glob("*.spice"))})
    if prefix:
        meta, signals = read_prefix(path)
        return dict(result, **meta, verdict="incomplete", levels=level_peaks(d, signals))
    time, signals = read_raw(path, src["stop_ps"])
    if start_ps is not None:
        result.update(audit_start_ps=start_ps, raw_samples=len(time))
        time, signals = window(time, signals, start_ps)
        if time[0] >= src["rise_ps"]:
            raise ValueError("no samples before launch")
        result["first_sample_ps"] = round(time[0], 3)
    current = signals.pop("i(vdd)")
    energy = -vdd*sum((b-a)*(x+y)/2 for a,b,x,y in zip(time, time[1:], current, current[1:]))
    roots = [src["rise_ps"] + i*src["period_ps"] for i in range(len(src["words"]))]
    report = audit(d, time, signals)
    trials, delays, common = phases(d, time, signals, roots)
    hold = launch(d, time, signals, roots)
    # audit() always tries a 2T read. Keep that result with the other read trials.
    errors = dict(report["errors"])
    errors.pop("q", None)
    if not delays:
        errors["q"] = 1
    if hold["failures"]:
        errors["launch"] = len(hold["failures"])
    report.pop("overlap", None)
    # The first period may end before any product appears on loaded wires.
    report.pop("first_products", None)
    report.pop("first_levels", None)
    peaks = tx_peaks(d, time, signals, roots)
    quality = pulse_quality(d, time, signals)
    for name in ("taps", "timing"):
        worst = quality[name]["max_reset"]
        if worst and worst["volts"] >= .1*vdd:
            errors[name+"_reset"] = 1
    guarded = [delay for delay in delays if delay % 10 == 0
               and delay-20 in delays and delay+20 in delays and
               any(a <= delay-20 and delay+20 <= b for a, b in common)]
    if "carry_read_ps" in d:
        result["carry_read_ps"] = d["carry_read_ps"]
        if d["carry_read_ps"] not in guarded:
            errors["fixed_read"] = 1
    return dict(result, samples=len(time), samples_sha256=payload_sha256(path),
                energy_pj=round(energy, 6), energy_per_launch_pj=round(energy/len(roots), 6),
                half_supply=half_supply_overlap(d, time, signals),
                quality=quality, audit_at_2t=report, read_trials=trials, passing_q_delays_ps=delays,
                common_q_bands_ps=common, guarded_read_ps=guarded, tx_peaks=peaks, launch=hold,
                errors=errors, verdict="fail" if errors else "pass")
