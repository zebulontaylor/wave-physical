"""Measure a connected burst including every pulse, launch pin and registered read."""

from hashlib import sha256
import json
import re

from surfing.compact_rc import dot
from surfing.compact_wire import measure as wire
from surfing.extracted.check import reads
from surfing.readout import connected, registered, replay, stress
from surfing.registered_pvt import limits
from surfing.routed_pvt.run import complete_overlap, hardware
from surfing.tile import trace
from surfing.tile.measure import span


# Pin observations use the same checker and 1.8 V amplitude scale as the TT archive.
# Pulse quality and energy use the original voltages.
READ_OFFSET = {"ff": 100, "tt": 160, "ss": 480}
TX_SEARCH = {"ff": 130, "tt": 200, "ss": 620}


def receiver(d):
    rd = registered.readout(d)
    rd["read_delay_ps"] = d["source"]["period_ps"] + READ_OFFSET[d["corner"]]
    return rd


def capture(rd, events):
    period = rd["source"]["period_ps"]
    cycles = rd["cycles"]

    def extent(pins):
        return span([s for pin in pins for s in events["slew_ps"][pin]])

    budget = limits.capture(rd["corner"], extent(rd["pins"]["q"]),
                            extent(rd["capture_clocks"]), period, cycles)
    useful = len(rd["source"]["words"]) - connected.DRAIN
    return connected.read_bank(dict(rd, capture_budget=budget), events,
                               bits=40, drain=cycles, useful=useful)


def read_ports(rd, t, s):
    words = rd["source"]["words"][:-connected.DRAIN]
    expected = [connected.run.graph.reference("tile", word) for word in words]
    delay = rd["cycles"] * rd["source"]["period_ps"] + rd["read_delay_ps"]
    stamps = [r + delay for r in replay.roots(rd)[:-connected.DRAIN]]
    rows = reads(t, s, rd["capture_q"], stamps, expected, rd["supply_v"])
    return dict(delay_ps=delay, samples=rows, bad_bits=sum(r["bad_bits"] for r in rows))


def startup(d, t, s):
    """All 40 routed clear pins must release before any receiver rail asserts."""
    vdd = d["supply_v"]
    released, received = [], []
    for bit in range(40):
        clear = s[f"pin_xrx{bit}_clear"]
        q = s[f"pin_xout{bit}_d"]
        event = trace.edges(t, clear, .1 * vdd)
        if (clear[0] < .9 * vdd or q[0] > .1 * vdd or event["rise_ps"]
                or len(event["fall_ps"]) != 1):
            raise ValueError(f"bad initial clear or release on bit {bit}")
        released.extend(event["fall_ps"])
        for rail in ("one", "zero"):
            rx = s[f"pin_xrx{bit}_{rail}"]
            if rx[0] > .1 * vdd:
                raise ValueError(f"active rail at startup on bit {bit}")
            received.extend(trace.edges(t, rx, .5 * vdd)["rise_ps"])
    if not received or max(released) >= min(received):
        raise ValueError("receiver clear did not precede the first rail pulse")
    return dict(clear_pins=len(released), release_10_ps=span(released), first_rx_50_ps=min(received))


def quiet_tail(d, time, signals):
    pins = {"clk", *d["capture_clocks"]}
    pins.update(n for n in signals if re.fullmatch(
        r"(?:[tnf]\d+|b\d+_\d+|spine\d*|lc\d+|pin_xl\d+_gate_n|"
        r"pin_xg\d+_[abc][tf]|pin_xrx\d+_(?:one|zero))", n))
    threshold = d["supply_v"] * .1
    last = max(i for pin in pins for i, v in enumerate(signals[pin]) if v > threshold)
    return dict(pins=len(pins), quiet_ps=round(time[-1] - time[min(last + 1, len(time) - 1)], 3))


def pulse_errors(row, supply):
    errors = {}
    launches = len(row["source"]["words"])
    counts = dict(taps=48, timing=1096, gates=968, transmitters=256,
                  logic_inputs=2136, receiver_inputs=40)
    for family, groups in counts.items():
        metrics = row["quality"][family]
        if (metrics["groups"] != groups or metrics["expected_rises"] != launches * groups
                or metrics["observed_rises"] != launches * groups or metrics["incomplete_groups"]
                or metrics["min_peak"]["volts"] < .9 * supply
                or metrics["max_reset"]["volts"] >= .1 * supply):
            errors[family] = "incomplete pulse, peak or reset"
    if (row["half_supply"].get("ordered_driver_pulses") != launches * 1224
            or len(row["handoffs"]) != launches - 1 or row["timing"]["failures"]):
        errors["pulse_order"] = "missing handoff or timing pulse"
    if row["tail"]["quiet_ps"] <= 0:
        errors["tail"] = "no quiet interval"
    return errors


def measure(d, work, t, s):
    from surfing.registered_pvt.run import clock_rows, clock_screen, input_screen, normalized
    base = dot.measure(d, work)
    keys = ("energy_pj", "coverage", "handoffs", "timing", "quality", "half_supply",
            "shared_inputs", "includes_sha256", "source")
    result = {k: base[k] for k in keys}
    result["complete_overlap"] = complete_overlap(result)
    rd = receiver(d)
    result.update(hardware=hardware(d["deck"]), cycles=d["cycles"], event_scale_v=registered.VDD,
                  tail=quiet_tail(d, t, s), port_reads=read_ports(rd, t, s))
    # Supersede only the ideal-port TX search and the unregistered 2T read.
    errors = {k: v for k, v in base["errors"].items() if k not in ("q", "launch")}
    errors.update(pulse_errors(result, d["supply_v"]))
    try:
        result["startup"] = startup(d, t, s)
    except ValueError as exc:
        errors["startup"] = str(exc)
    if errors:
        result["first"] = {k: v for k, v in base["audit_at_2t"]["first"].items() if k != "q"}
    try:
        clocks = clock_rows(d, t, s)
        result["screen"] = clock_screen(d["corner"], d["source"]["period_ps"], clocks)
        if not result["screen"]["passed"]:
            errors["clock"] = "out-of-table slew or pulse-width failure"
    except ValueError as exc:
        errors["clock"] = str(exc)
    scaled = normalized(s, d["supply_v"])
    try:
        result.update(input_screen(d, t, scaled))
        origins = [r + TX_SEARCH[d["corner"]] for r in replay.roots(d)]
        tx = result["tx"] = wire.launch(d, t, s, origins)
        if tx["launch_10pct_delay_ps"]:
            tx["launch_10pct_delay_ps"] = [round(value + TX_SEARCH[d["corner"]], 3)
                                            for value in tx["launch_10pct_delay_ps"]]
        if tx["failures"] or tx["transmitters"] != 128:
            errors["tx"] = "incomplete launch"
        if not result["launch"]["passed"]:
            errors["launch"] = "negative launch margin"
    except ValueError as exc:
        errors["launch"] = str(exc)
    try:
        events = connected.observations(rd, t, scaled)
        payload = (json.dumps(events, separators=(",", ":"), allow_nan=False) + "\n").encode()
        (work / "pvt-pins.json").write_bytes(payload)
        result["events_sha256"] = sha256(payload).hexdigest()
        result["output"] = capture(rd, events)
        failure = registered.capture_failure(result["output"])
        if failure:
            errors["capture"] = failure
    except ValueError as exc:
        errors["capture"] = str(exc)
    if result["port_reads"]["bad_bits"]:
        errors["ports"] = result["port_reads"]["bad_bits"]
    if d.get("stress"):
        result["stress"] = True
        try:
            guards = stress_guards(rd, t, s, base["samples_sha256"])
            payload = (json.dumps(guards, separators=(",", ":"), allow_nan=False) + "\n").encode()
            (work / "pvt-guards.json").write_bytes(payload)
            result["guards_sha256"] = sha256(payload).hexdigest()
            if "output" in result:
                result["recovery"] = stress.verify(dict(result, errors=errors,
                                                         samples_sha256=base["samples_sha256"]), guards)
        except ValueError as exc:
            errors["guards"] = str(exc)
    return dict(result, errors=errors, passed=not errors)


def stress_guards(rd, t, s, digest):
    """Retain the actual worst joint reset samples and ±20 ps registered reads."""
    words = rd["source"]["words"][:-connected.DRAIN]
    roots = replay.roots(rd)[:-connected.DRAIN]
    expected = [connected.run.graph.reference("tile", w) for w in words]
    delay = rd["cycles"] * rd["source"]["period_ps"] + rd["read_delay_ps"]
    pins = rd["capture_q"]
    ports = [reads(t, s, pins, [r + delay + offset for r in roots], expected, rd["supply_v"])
             for offset in (-stress.GUARD, 0, stress.GUARD)]
    common = wire.common_reads(t, s, pins, expected, roots, rd["supply_v"])
    return dict(samples_sha256=digest, guard_ps=stress.GUARD, read_ps=delay, port_samples=ports,
                common_ps=[span(x) for x in common], recovery=stress.recoveries(t, s))
