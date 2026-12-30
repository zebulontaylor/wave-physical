"""Check local clock and data pins in an ungapped or intermittent DOT8 run."""

import json
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from hashlib import sha256

from surfing.compact_rc import dot
from surfing.compact_wire import measure as wire
from surfing.dot8.bench import FIRST, HERE, PERIOD, VDD, halves, hardware
from surfing.extracted import check, cone
from surfing.readout import liberty
from surfing.readout import registered as reg
from surfing.reference.measure import band, energy
from surfing.root_drive import drive
from surfing.tile import trace
from surfing.tile.measure import expected, span


def arithmetic(d, t, s, edges):
    """Associate each driver and receiver rail with its expected arithmetic bit."""
    words = d["source"]["words"]
    g = d["graph"]
    truth = [expected(g, w) for w in words]
    counts = cone.check_cone(g, truth, t, s, edges, VDD, False)
    del counts["timing"]["peak_v"]
    failures = {}
    for i, source in enumerate(g["outputs"]):
        pair = [f"pin_xrx{i}_one", f"pin_xrx{i}_zero"]
        reason = check.logic(pair, [row[source] for row in truth], edges, s, t, VDD)
        if reason:
            failures[pair[0]] = reason
    counts["receivers"] = dict(pairs=len(g["outputs"]), failures=failures)
    quality = wire.pulse_quality(d, t, s)
    timing = dot.timing_quality(d, t, s, edges)
    overlap = wire.half_supply_overlap(d, t, s)
    handoffs = dot.handoffs(d, edges)
    passed = (
        not any(r["failures"] for r in counts.values())
        and counts["drivers"]["pairs"] == len(g["inputs"]) + len(g["nodes"])
        and counts["sinks"]["pairs"] == sum(len(n["args"]) for n in g["nodes"])
        and not timing["failures"]
        and all(
            not row["incomplete_groups"]
            and row["observed_rises"] == row["expected_rises"]
            and row["min_peak"]["volts"] >= 1.62
            and row["max_reset"]["volts"] < 0.18
            for row in quality.values()
        )
        and "ordered_driver_pulses" in overlap
        and isinstance(handoffs, list)
    )
    step = len(words) // sum(bool(x) for x in d["slots"])
    result = dict(counts=counts, quality=quality, timing_failures=timing["failures"], passed=passed)
    if "ordered_driver_pulses" in overlap and isinstance(handoffs, list):
        result["ordered_driver_pulses"] = overlap["ordered_driver_pulses"]
        result["useful_handoffs"] = [
            dict(handoffs[j], live=overlap["tx"][j]) for j in range(0, len(words), step)
        ]
        result["passed"] &= all(
            handoff["live"]["old_arithmetic_high"] > 0
            and handoff["tx"]["before_first_rx"] == 64
            and handoff["products"]["before_first_rx"] == 64
            for handoff in result["useful_handoffs"]
        )
    return result


class Measurements:
    """Use actual threshold crossings on every individual DFF and latch clock."""

    def __init__(self, time, signals):
        self.t = time
        self.s = signals
        self.e = {p: trace.edges(time, v, VDD / 2) for p, v in signals.items()}
        self.seen = {}
        self.failures = []
        self.metrics = defaultdict(lambda: defaultdict(list))

    def require(self, ok, *reason):
        if not ok:
            self.failures.append(list(reason))

    def clock(self, name, count, invert=False):
        if name in self.seen:
            return self.seen[name]
        for level in (0.1, 0.5, 0.9):
            pulse = trace.edges(self.t, self.s[name], VDD * level)
            if [b for _, b in reg.transitions(pulse)] != [int(not invert), int(invert)] * count:
                raise ValueError(f"incomplete clock {name} at {level}")
        row = self.e[name]
        r, f = row["rise_ps"], row["fall_ps"]
        boundaries = reg.transitions(row)
        widths = {0: [], 1: []}
        for (a, b), (c, _) in zip(boundaries, boundaries[1:]):
            widths[b].append(c - a)
        slew = reg.slews(self.t, self.s[name], VDD)
        self.seen[name] = dict(
            rise_ps=r,
            fall_ps=f,
            high_ps=span(widths[1]),
            low_ps=span(widths[0]) if widths[0] else [],
            rise_slew=span(slew[:count]),
            fall_slew=span(slew[count:]),
        )
        return self.seen[name]

    def check(self, pin, when, want):
        value, a, b = band(self.t, self.s[pin], when, VDD)
        self.require(value == want, pin, when, "saw", value, "expected", want)
        return (value, round(a, 3), round(b, 3))

    def bank(self, group, pin, clock, values, *, apertures=None):
        m = self.metrics[group]
        for k in ("high_ps", "low_ps", "rise_slew", "fall_slew"):
            m[k].extend(clock[k])
        if apertures is None:
            m["data_slew"].extend(reg.slews(self.t, self.s[pin], VDD))
        else:
            for start, end in apertures:
                i, j = bisect_left(self.t, start), bisect_right(self.t, end)
                m["data_slew"].extend(reg.slews(self.t[i:j], self.s[pin][i:j], VDD))
        for edge, value in zip(clock["rise_ps"], values, strict=True):
            if value is None:
                continue
            _, a, b = self.check(pin, edge, value)
            m["setup"].append(edge - a)
            m["hold"].append(b - edge)

    def intervals(self, group):
        return {k: span(a) for k, a in self.metrics[group].items() if a}


def margins(metrics, group):
    """Apply the same TT limits and uncertainty guards as the registered-dot bench."""
    if group in ("request", "latch"):
        rise, fall = (liberty.ceiling(metrics[k]) for k in ("rise_slew", "fall_slew"))
        data = liberty.ceiling(metrics["data_slew"])
        limits = liberty.constraints("dlxtn_1", data, rise, fall)
        guard = 32 if group == "request" else 26
        budget = dict(
            setup=limits["setup"] + guard,
            hold=limits["hold"] + guard,
            low_ps=limits["low"] + (29 if group == "request" else 26),
        )
        if "tx_pre" in metrics:
            budget.update(tx_pre=20, tx_post=26)
    else:
        slew = span(metrics["rise_slew"] + metrics["fall_slew"])
        limits = liberty.capture(metrics["data_slew"], slew)
        budget = dict(
            setup=limits["setup"], hold=limits["hold"], high_ps=limits["high"], low_ps=limits["low"]
        )
        if group in ("cpu", "input"):
            budget["high_ps"] += 3
            budget["low_ps"] += 3
    slack = {k: round(metrics[k][0] - value, 3) for k, value in budget.items()}
    return dict(measured_ps=metrics, budget_ps=budget, slack_ps=slack, passed=min(slack.values()) >= 0)


def observe(d, t, s):
    m = Measurements(t, s)
    slots = d["slots"]
    words = d["source"]["words"]
    valid = [i for i, item in enumerate(slots) if item]
    stride, extra = divmod(len(words), len(valid))
    if extra or stride not in (2, 5):
        raise ValueError("expected two useful pulses or two plus three drain pulses")
    clk_count = 5 * len(valid)
    cpu = m.clock("slow_clk", len(slots) + 1)
    roots = [FIRST + i * PERIOD for i in range(len(slots) + 1)]
    if cpu["rise_ps"] != roots or cpu["high_ps"] != [380, 380]:
        raise ValueError("wrong CPU clock")
    active = [roots[i] for i in valid]
    source = m.clock("clk", clk_count)
    launches = source["rise_ps"]
    port = m.clock("port_clk", clk_count)
    select = m.clock("select", len(valid))
    bursts = []
    for n, root in enumerate(active):
        base = 5 * n
        times = launches[base : base + 5]
        local = [round(x - root, 3) for x in times]
        m.require(0 < local[0] <= local[-1] < PERIOD, "misplaced clocks", root, local)
        m.require(
            times[0] < select["rise_ps"][n] < times[1] < times[-1] < select["fall_ps"][n] < root + PERIOD,
            "wrong select phase",
            root,
        )
        bursts.append(
            dict(
                slot=valid[n],
                rise_ps=local,
                intervals_ps=span([b - a for a, b in zip(times, times[1:])]),
                select_ps=span([select[k][n] - root for k in ("rise_ps", "fall_ps")]),
            )
        )
    clocks = dict(cpu=cpu, source=source, port=port, select=select, bursts=bursts)
    m.bank("request", "burst_en", cpu, [int(bool(x)) for x in slots] + [0])
    for j, row in enumerate([*slots, None]):
        m.check("burst_enq", roots[j], int(bool(row)))
    for i in range(64):
        levels = [(halves(x)[i // 32] >> (i % 32)) & 1 if x else 0 for x in slots] + [0]
        m.bank("input", f"in{i}", cpu, levels)
        for root, level in zip(roots, levels):
            _, a, b = m.check(f"held{i}", root + 600, level)
            if root < roots[-1]:
                m.require(b >= root + PERIOD, "early input release", i, root, b)

    fields = []
    for row in slots:
        if row:
            lo, hi = halves(row)
            fields.extend([lo, hi, hi, hi, hi])
    if len(d["groups"]) != 32:
        raise ValueError("expected 32 routed TX channels")
    # Measure all transitions up to select release, including the launch
    # before the first close. The 10/90% setup and hold checks still use
    # the complete waveform, including idle changes between commands.
    apertures = list(zip(active, select["fall_ps"], strict=True))
    excursion, tx_lead, tx_trail, idle_high = [], [], [], []
    for i, channel in enumerate(d["groups"]):
        clk = m.clock(f"pin_xl{i}_gate_n", clk_count)
        m.bank("latch", f"pin_xl{i}_d", clk, [w >> i & 1 for w in fields], apertures=apertures)
        for k, (_, drop) in enumerate(apertures):
            lo, hi = fields[5 * k : 5 * k + 2]
            if ((lo ^ hi) >> i) & 1:
                continue
            j, z = bisect_left(t, drop), bisect_left(t, active[k] + PERIOD)
            pin = f"pin_xl{i}_d"
            high = (lo >> i) & 1
            error, when = max((abs(s[pin][idx] - VDD * high), t[idx]) for idx in range(j, z))
            if high:
                tx_min = min(s[f"pin_xtx{i}_d"][j:z])
                idle_high.append((round(VDD - error, 6), round(tx_min, 6)))
                m.require(tx_min >= 0.9 * VDD, "idle select change reached TX", i, k)
            if error > 0.1 * VDD:
                excursion.append((round(error, 6), pin, round(when, 3), high))
                m.require(error < VDD / 2, "idle select glitch crossed half supply", pin, when)
        en = trace.edges(t, s[f"f{channel[0]}"], 0.1 * VDD)
        tx = m.metrics["latch"]
        tx["latency"].extend(e - r for e, r in zip(clk["rise_ps"], launches, strict=True))
        for k, (word, a, b) in enumerate(zip(words, en["rise_ps"], en["fall_ps"], strict=True)):
            _, left, right = m.check(f"pin_xtx{i}_d", (a + b) / 2, word >> i & 1)
            tx["tx_pre"].append(a - left)
            tx["tx_post"].append(right - b)
            tx_lead.append((round(a - left, 3), i, k, a, left))
            tx_trail.append((round(right - b, 3), i, k, b, right))

    if words != [word for i, word in enumerate(fields) if i % 5 < stride]:
        raise ValueError("arithmetic operands do not correspond to accepted CPU operands")
    answer = [reg.connected.run.graph.reference("dot4", w) for w in fields]
    captured, previous = [], 0
    for i in range(0, len(answer), 5):
        captured.extend([previous] * 3 + answer[i : i + 2])
        previous = answer[i + 1]
    # Shadow clocks sample the macro's old Q just after its own DFF clocks.
    # Before the first ever macro edge, this Q has no initialization contract.
    old = [None] + captured[:-1]
    sample = [dict(slot=j, words=fields[5 * k : 5 * k + 2], bits=[]) for k, j in enumerate(valid)]
    for i in range(10):
        group = int(i >= 7)
        early = m.clock(f"pin_xout{i}_clk", clk_count)
        copy = m.clock(f"save{group}", clk_count, invert=True)
        m.bank("capture", f"pin_xout{i}_d", early, [w >> i & 1 for w in captured])
        m.bank("shadow", f"out{i}", copy, [None if w is None else w >> i & 1 for w in old])
        for label, vals in (("capture", early), ("shadow", copy)):
            m.metrics[label][f"delay_{group}"].extend(
                edge - r for edge, r in zip(vals["rise_ps"], launches, strict=True)
            )
        for j, slot in enumerate(valid):
            n = j * 5
            first, second = answer[n : n + 2]
            a = m.check(f"out{i}", copy["rise_ps"][n + 4], first >> i & 1)
            stamp = roots[slot + 1]
            low = m.check(f"first{i}", stamp, first >> i & 1)
            high = m.check(f"out{i}", stamp, second >> i & 1)
            sample[j]["bits"].append(
                [early["rise_ps"][n + 3], copy["rise_ps"][n + 4], early["rise_ps"][n + 4], *a, *low, *high]
            )
        for pin, half in ((f"first{i}", 0), (f"out{i}", 1)):
            values = [None] * (len(slots) + 1)
            for k, j in enumerate(valid):
                values[j + 1] = answer[5 * k + half] >> i & 1
            m.bank("cpu", pin, cpu, values)
    banks = {k: margins(m.intervals(k), k) for k in m.metrics}
    return dict(
        bursts=clocks,
        pins=sample,
        tx_lead=min(tx_lead),
        tx_trail=min(tx_trail),
        return_levels=return_levels(t, s, roots, valid, answer, banks["cpu"]["budget_ps"]),
        idle_excursions=dict(
            count=len(excursion),
            worst=max(excursion, default=None),
            held_high=len(idle_high),
            min_d_v=min((x for x, _ in idle_high), default=None),
            min_tx_v=min((x for _, x in idle_high), default=None),
        ),
        banks=banks,
        errors=m.failures,
        arithmetic=arithmetic(d, t, s, m.e),
        tail=reg.routed.quiet_tail(d, t, s),
    )


def return_levels(t, s, roots, valid, answer, budget):
    """Include the samples bracketing both ends of the CPU setup/hold interval."""
    rows = []
    for j, slot in enumerate(valid):
        edge = roots[slot + 1]
        left = bisect_left(t, edge - budget["setup"]) - 1
        right = bisect_right(t, edge + budget["hold"]) + 1
        hi, lo = [], []
        for k, base in enumerate(("first", "out")):
            for i in range(10):
                voltages = s[f"{base}{i}"][left:right]
                if answer[5 * j + k] >> i & 1:
                    hi.append(min(voltages))
                else:
                    lo.append(max(voltages))
        rows.append(
            dict(
                slot=slot,
                low_max_mv=round(1000 * max(lo), 4) if lo else None,
                high_min_mv=round(1000 * min(hi), 4) if hi else None,
            )
        )
    return rows


def summarize(pins):
    """Reconstruct simultaneous fixed-edge reads and both partial sums."""
    rows = []
    for row in pins:
        slot, bits = row["slot"], row["bits"]
        sample = FIRST + (slot + 1) * PERIOD
        if len(bits) != 10:
            raise ValueError("incomplete output banks")
        expected = [reg.connected.run.graph.reference("dot4", w) for w in row["words"]]
        wrong = 0
        observed = []
        for k, start in enumerate((6, 9)):
            fields = [bit[start] for bit in bits]
            wrong += sum(x != expected[k] >> i & 1 for i, x in enumerate(fields))
            observed.append(None if None in fields else sum(x << i for i, x in enumerate(fields)))
        lower = max(max(b[7], b[10]) for b in bits)
        upper = min(min(b[8], b[11]) for b in bits)
        for i, b in enumerate(bits):
            if not b[0] < b[1] < sample or not b[0] < b[2] < sample:
                raise ValueError("clock order inconsistent with two registered partials")
            wrong += b[3] != (expected[0] >> i & 1)
        rows.append(
            dict(
                slot=slot,
                expected=expected,
                observed=observed,
                expected_sum=sum(expected),
                errors=wrong,
                sample_ps=sample,
                common_ps=[lower, upper],
                valid_before_ps=round(sample - lower, 3),
                valid_after_ps=round(upper - sample, 3),
            )
        )
    return rows


def collect(d, dest):
    t, s = drive.samples(d, dest)
    row = observe(d, t, s)
    raw = dest / "trace.raw"
    with raw.open("rb") as fp:
        version = re.search(rb"ngspice-[\d.]+", fp.read(512))[0].decode()
    models = {p.name: reg.hd.digest(p) for p in sorted(dest.glob("*.spice"))}
    if models != reg.read(HERE.parent / "registered_pvt/models.json")["tt"]:
        raise ValueError("unexpected transistor models")
    row["reads"] = summarize(row["pins"])
    (select,) = re.findall(r"^Cburst_set_n burst_set_n 0 ([\d.]+)f$", d["deck"], re.M)
    row["select_ff"] = float(select)
    row.update(
        source=d["source"],
        slots=d["slots"],
        annotation=d["annotation"],
        samples=len(t),
        ngspice=version,
        deck_sha256=sha256(d["deck"].encode()).hexdigest(),
        samples_sha256=trace.payload_sha256(raw),
        includes_sha256=models,
        hardware=hardware(),
        energy=energy(t, s["i(vdd)"], VDD, row["bursts"]["cpu"]["rise_ps"]),
        max_current_ma=round(-min(s["i(vdd)"]) * 1000, 3),
        supply_v=VDD,
        corner=d["corner"],
        temperature_c=d["temperature_c"],
        step_ps=5,
    )
    row["passed"] = (
        not row["errors"]
        and all(b["passed"] for b in row["banks"].values())
        and not any(x["errors"] for x in row["reads"])
        and row["arithmetic"]["passed"]
        and row["tail"]["quiet_ps"] > 0
    )
    (dest / "results.json").write_text(json.dumps(row, indent=2, allow_nan=False) + "\n")
    return row
