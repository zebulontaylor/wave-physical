"""Check every pulse pair, measured inter-word gap and receiver read."""

from collections import Counter
from hashlib import sha256
import math
import re

from surfing.compact_rc.measure import extrema
from surfing.compact_wire.measure import common_reads, launch, pulse_quality
from surfing.extracted.check import gate_inputs, issue, logic, reads
from surfing.review.phase import stored_edges
from surfing.tile.measure import check_q, overlap, span, transactions
from surfing.tile.trace import edges, events, payload_sha256, read_raw

from .emit import evaluate, launch_ids, metadata, pair
from .diagnostics import recovery, trigger

GUARD_PS = 20


def launch_timing(d):
    """Both output pairs of a double transmitter use its single timing input."""
    g, groups = d["graph"], d["groups"]
    ids = launch_ids(g)
    if (any(len(group) not in (1, 2) for group in groups)
            or sorted(i for group in groups for i in group) != g["inputs"]):
        raise ValueError("invalid transmitter grouping")
    if "input_bits" in g and "tx_bits" not in d:
        raise ValueError("missing transmitter input mapping")
    fast = {}
    for group, bit in zip(groups, d.get("tx_bits", g["inputs"]), strict=True):
        for i in group:
            if ids[i] != bit:
                raise ValueError("transmitter grouping changes the logical input bit")
            fast[i] = f"f{group[0]}"
    if [fast[group[0]] for group in groups] != d["pins"]["leaves"][0]:
        raise ValueError("transmitter timing leaves differ from the physical groups")
    return fast


def receiver(d, time, volts, traces, roots, rx, read_ps):
    """Choose one guarded read for the burst, or require the specified delay."""
    expected, q, vdd = d["expected"], d["pins"]["q"], d["supply_v"]
    bands = common_reads(time, volts, q, expected, roots, vdd)
    result = dict(common_q_bands_ps=[span(band) for band in bands], read_ps=read_ps,
                  fixed=read_ps is not None, guard_ps=GUARD_PS)
    if read_ps is None and bands:
        a, b = max(bands, key=lambda band: band[1]-band[0])
        read_ps = result["read_ps"] = round((a+b)/2)
    if (read_ps is None or not math.isfinite(read_ps) or read_ps <= GUARD_PS
            or read_ps + GUARD_PS >= time[-1] - roots[-1]):
        return dict(result, failure="no read inside the transient")
    stamps = [r + read_ps for r in roots]
    result["samples"] = reads(time, volts, q, stamps, expected, vdd)
    try:
        stored_edges(dict(pins=d["pins"], supply_v=vdd, edges=traces), time, volts)
        ends = []
        for shift in (0, -GUARD_PS, GUARD_PS):
            samples = check_q(time, volts, traces, dict(q=q, outputs=rx), expected,
                              [stamp + shift for stamp in stamps], vdd)
            if shift == 0:
                ends = [row["stable_ps"] for row in samples]
        result["margin_ps"] = [
            round(min(t-a for t, (a, _) in zip(stamps, ends, strict=True)), 3),
            round(min(b-t for t, (_, b) in zip(stamps, ends, strict=True)), 3)]
        if min(result["margin_ps"]) < GUARD_PS:
            raise ValueError("less than 20 ps on either side of the read")
    except (ValueError, IndexError) as err:
        result["failure"] = str(err)
    return result


def audit(d, time, volts, read_ps=None, diagnostics=None, *, roots=None, input_check=launch):
    """Check consecutive launches or an explicit schedule with idle clock slots."""
    g, pins, src = d["graph"], d["pins"], d["source"]
    tx_fast = launch_timing(d)
    static = set()
    if "selection" in d:
        from .fast import validate
        from .emit import levels
        static, _ = validate(g, d["selection"])
        expected = [[f"f{i}" for i in bank if i not in static] for bank in levels(g)[1:]]
        if expected != pins["leaves"][1:]:
            raise ValueError("timing leaves differ from FAST plan")
        for node in g["nodes"]:
            i = node["id"]
            if d["physical_kinds"][f"xg{i}"] != node["op"] + ("_static" if i in static else ""):
                raise ValueError(f"FAST master differs at gate {i}")
    vdd = d["supply_v"]
    nominal = d["annotation"].get("ideal")
    n = len(src["words"])
    if roots is None:
        roots = [src["rise_ps"] + i*src["period_ps"] for i in range(n)]
    else:
        roots = list(roots)
        if (len(roots) != n or any(not math.isfinite(t) for t in roots)
                or any(b-a < src["period_ps"] for a, b in zip(roots, roots[1:]))):
            raise ValueError("expected ordered launch slots at least one period apart")
    traces = {pin: edges(time, values, .5*vdd) for pin, values in volts.items()}
    if traces["clk"]["rise_ps"] != roots:
        raise ValueError("root edges do not match launch schedule")
    truth = [evaluate(g, w)[0] for w in src["words"]]
    want = [list(bits) for bits in zip(*truth, strict=True)]
    errors, first = Counter(), {}

    def fail(kind, pin, reason):
        errors[kind] += 1
        if kind not in first:
            first[kind] = dict(pin=pin, reason=reason, edges=traces[pin])

    taps = [p for chain in pins["spines"] for p in chain]
    leaves = [p for layer in pins["leaves"] for p in layer]
    for pin in dict.fromkeys(["clk", *d["roots"], *taps, *leaves]):
        bad = issue([pin], volts, traces, vdd)
        low = edges(time, volts[pin], .1*vdd)
        if (bad or len(traces[pin]["rise_ps"]) != n or
                any(len(low[key]) != n for key in ("rise_ps", "fall_ps"))):
            fail("timing", pin, bad or "wrong 10% or 50% crossing count")

    inputs = input_check(d, time, volts, roots)
    for pin, reason in inputs["failures"].items():
        fail("launch", pin, reason)

    def checked(group, names, bits):
        bad = logic(names, bits, traces, volts, time, vdd)
        if diagnostics is not None and bad in (None, "overlap"):
            recovery(diagnostics.setdefault(group, {}), names,
                     events(names, traces), time, volts, vdd)
        if bad:
            fail(group, names[0], bad)
            if "pair" not in first[group]:
                first[group].update(pair={p: traces[p] for p in names}, expected=bits)
            return None
        return events(names, traces)

    data = {}
    for i, bits in enumerate(want):
        pulses = checked("driver", pair(i), bits)
        if pulses is not None:
            data[i] = pulses
            if i in static:
                continue
            timing = tx_fast.get(i, f"f{i}")
            fast = traces[timing]["rise_ps"]
            if len(fast) == n and any(abs(t-f) > src["period_ps"]/2
                                      for (t, _, _), f in zip(pulses, fast, strict=True)):
                fail("phase", timing, "rise outside half a period of its local timing pulse")

    minima = {}
    combinations = 0
    for node in g["nodes"]:
        i = node["id"]
        args = []
        patterns = set()
        for (j, names), inv in zip(gate_inputs(node), node["invert"], strict=True):
            if nominal:
                pulses = data.get(j)
                if pulses and inv:
                    pulses = [(t, w, bit ^ inv) for t, w, bit in pulses]
                args.append(pulses)
            else:
                args.append(checked("logic_input", names, [bit ^ inv for bit in want[j]]))
        if any(pulses is None for pulses in args):
            continue
        # All selected rails must overlap at this gate and clear together
        # before any argument of the following launch reaches half supply.
        previous = None
        pin = f"t{i}" if i in static else f"f{i}"
        fast = None if i in static else traces[pin]
        for k, window in enumerate(zip(*args, strict=True)):
            if fast is None and i in data:
                # A static gate follows the enabling inputs without a timing pin.
                # Either false input can assert the false rail of a static AND.
                t, _, bit = data[i][k]
                start = max(a for a, _, _ in window) if bit else min(
                    a for a, _, value in window if not value)
                if not 0 < t - start < src["period_ps"]:
                    fail("causality", pin, f"gate {i} launch {k} outside input propagation interval")
            if (diagnostics is not None and i in data and fast is not None
                    and len(fast["rise_ps"]) == len(fast["fall_ps"]) == n):
                trigger(diagnostics.setdefault("triggers", {}), node["op"], i, k, window,
                        data[i][k], (fast["rise_ps"][k], fast["fall_ps"][k]))
            patterns.add(tuple(e[2] for e in window))
            rise, fall = zip(*((t, t+w) for t, w, _ in window))
            values = dict(overlap=min(fall)-max(rise))
            if previous is not None:
                values["gap"] = min(rise)-previous
            previous = max(fall)
            for key, value in values.items():
                if value <= 0:
                    fail(key, pin, f"gate {i} launch {k} has {value:.3f} ps")
                if key not in minima or value < minima[key]["ps"]:
                    minima[key] = dict(gate=i, launch=k, ps=round(value, 3))
        combinations += len(patterns)

    rx = pins["outputs"] if nominal else [
        [f"pin_xrx{k}_one", f"pin_xrx{k}_zero"] for k in range(len(pins["q"]))]
    decoded = [checked("receiver", names, [word >> k & 1 for word in d["expected"]])
               for k, names in enumerate(rx)]
    waves = []
    if len(data) == len(want) and all(decoded):
        tx = transactions(g["inputs"], data, n)
        outputs = transactions(range(len(rx)), decoded, n)
        waves = overlap(g, tx, outputs, data)
    q = receiver(d, time, volts, traces, roots, rx, read_ps)
    if "failure" in q:
        errors["q"] += 1
    coverage = dict(launches=n, drivers=len(want), driver_events=n*len(want),
                    gate_input_pairs=sum(len(node["args"]) for node in g["nodes"]),
                    timing_leaves=len(leaves), taps=len(taps), receivers=len(rx),
                    q_bits=n*len(rx), gates=Counter(node["op"] for node in g["nodes"]),
                    observed_patterns=combinations,
                    possible_patterns=sum(2**len(node["args"]) for node in g["nodes"]))
    return dict(verdict="fail" if errors else "pass", errors=errors, first=first,
                coverage=coverage, launch=inputs, inputs_at_half_supply=minima,
                quality=pulse_quality(d, time, volts), data_extrema=extrema(time, volts, traces),
                overlap=waves, common_q_bands_ps=q["common_q_bands_ps"], read_ps=q["read_ps"], q=q)


def measure(d, dest, read_ps=None, diagnostics=None):
    """Audit a complete matching transient. Preserve numerical failures as data."""
    # ngspice can abort at the final breakpoint and still flush a trace
    # whose time span matches. Reject that trace even on --measure-only.
    log = (dest/"run.log").read_text().lower()
    rows = re.findall(r"no\. of data rows\s*:\s*(\d+)", log)
    if len(rows) != 1 or any(term in log for term in ("abort", "error", "warning")):
        raise RuntimeError(f"check {dest/'run.log'}")
    if (dest/"run.sp").read_text() != d["deck"]:
        raise ValueError("deck differs from generated circuit")
    for name, text in d["cell_files"].items():
        if (dest/name).read_text() != text:
            raise ValueError(f"changed device library {name}")
    path = dest/"trace.raw"
    with path.open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    time, volts = read_raw(path, d["source"]["stop_ps"])
    if int(rows[0]) != len(time):
        raise ValueError("transient length differs from the simulator log")
    current = volts.pop("i(vdd)")
    energy = -d["supply_v"] * sum((b-a)*(x+y)/2 for a,b,x,y in
                                  zip(time, time[1:], current, current[1:]))
    meta = metadata(d)
    meta.pop("pins")
    return dict(meta, ngspice=version, samples=len(time), samples_sha256=payload_sha256(path),
                includes_sha256={p.name: sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(dest.glob("*.spice"))},
                energy_pj=round(energy, 6), cells=Counter(d["physical_kinds"].values()),
                **audit(d, time, volts, read_ps, diagnostics))
