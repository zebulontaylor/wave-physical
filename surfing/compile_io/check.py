"""Check a compiled pulse circuit from its external input pins through the output flops."""

from array import array
from collections import Counter
from hashlib import sha256
import json
import re

from surfing.compile import check as core, emit
from surfing.readout import connected, registered, replay, routed
from surfing.reference.measure import band
from surfing.registered_pvt import limits
from surfing.review.phase import stored_edges
from surfing.sync.check import slews
from surfing.tile import trace
from surfing.tile.measure import span

from . import clocking


def receiver(d):
    """Bind the decoded rail order and each local D pin, independent of output polarity."""
    count = len(d["capture_q"])
    if count != len(d["graph"]["outputs"]) or count != len(d["capture_clocks"]):
        raise ValueError("incomplete output bank")
    pins = dict(d["pins"], q=[f"pin_xout{i}_d" for i in range(count)])
    if not d["annotation"]["ideal"]:
        pins["outputs"] = [[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in range(count)]
    return dict(d, pins=pins)


def choices(d, time, volts):
    """Screen every capture index exposed by the drain without changing the requested test."""
    pending = len(d["source"]["words"]) - d["useful"]
    period = d["source"]["period_ps"]
    pins = d["pins"]["q"]
    clocks = d["capture_clocks"]
    signals = {}
    for group, names in (("data", pins), ("clock", clocks)):
        slopes = [x for name in names for x in slews(time, volts[name], registered.VDD)]
        if not slopes:
            raise ValueError(f"no transitions on {group} pins")
        signals[group] = span(slopes)
    edges = [trace.edges(time, volts[pin], registered.VDD / 2)["rise_ps"] for pin in clocks]
    roots = replay.roots(d)
    if any(len(times) != len(roots) for times in edges):
        raise ValueError("wrong clock count")
    captured = []
    for samples in zip(*edges, strict=True):
        word, setup, hold = 0, [], []
        for i, edge in enumerate(samples):
            actual, start, stop = band(time, volts[pins[i]], edge, registered.VDD)
            if actual is None:
                raise ValueError(f"unsettled D on {pins[i]} at {edge} ps")
            word |= actual << i
            setup.append(edge - start)
            hold.append(stop - edge)
        captured.append((word, min(setup), min(hold)))
    result = []
    for cycles in range(1, pending + 1):
        levels = [0] * cycles + list(d["expected"][:-cycles])
        limit = limits.capture(d["corner"], signals["data"], signals["clock"], period, cycles)
        errors = sum((a ^ b).bit_count() for (a, _, _), b in zip(captured, levels, strict=True))
        result.append(
            dict(
                cycles=cycles,
                wrong_bits=errors,
                setup_ps=round(min(v[1] for v in captured) - limit["setup"], 3),
                hold_ps=round(min(v[2] for v in captured) - limit["hold"], 3),
            )
        )
    return result


def capture(d, events):
    """Apply one preselected latency and one output read to the whole burst."""

    def slopes(pins):
        values = [x for pin in pins for x in events["slew_ps"][pin]]
        if not values:
            raise ValueError("no measured transitions")
        return span(values)

    budget = limits.capture(
        d["corner"],
        slopes(d["pins"]["q"]),
        slopes(d["capture_clocks"]),
        d["source"]["period_ps"],
        d["cycles"],
    )
    return connected.read_bank(
        dict(d, capture_budget=budget),
        events,
        bits=len(d["capture_q"]),
        drain=d["cycles"],
        useful=d["useful"],
    )


def input_check(d, time, volts, roots):
    """Associate early data changes with the correct word in a long low phase.

    The core locates D transitions within half a period of the given times.
    Center those windows on the data phase for early changes. The actual
    10% pulse and both D thresholds still define the setup and hold tests.
    """
    offset, insertion = d["data_offset_ps"], d.get("insertion_ps", 0)
    # A powered root shifts every association window by the same fixed
    # insertion. Keep actual pulse delays relative to the generator.
    shift = offset if (offset - insertion) * 2 <= -d["source"]["period_ps"] else insertion
    if shift == 0:
        return core.launch(d, time, volts, roots)
    inputs = core.launch(d, time, volts, [r + shift for r in roots])
    delays = inputs["launch_10pct_delay_ps"]
    if delays is not None:
        inputs["launch_10pct_delay_ps"] = [round(t + shift, 3) for t in delays]
    return inputs


def audit(d, time, volts, *, evidence=None):
    """Use the shared arithmetic checks, then qualify the actual latch and flop pins."""
    src, useful = d["source"], d["useful"]
    period = src["period_ps"]
    if not 0 < useful <= len(src["words"]) - d["cycles"] or d["cycles"] < 1:
        raise ValueError("incomplete drain")
    expected = [emit.evaluate(d["graph"], w)[1] for w in src["words"]]
    if expected != list(d["expected"]):
        raise ValueError("different expected result")
    report = core.audit(d, time, volts, input_check=input_check)
    # The asynchronous Q sweep is diagnostic. Each SR output instead drives a
    # flop sampled on its own clock wire. All arithmetic checks remain active.
    errors = {k: v for k, v in report["errors"].items() if k != "q"}
    first = dict(report["first"])
    supply = d["supply_v"]
    for family, row in report["quality"].items():
        if row["groups"] and (
            row["incomplete_groups"]
            or not row["max_reset"]
            or row["max_reset"]["volts"] >= round(0.1 * supply, 5)
            or row["min_peak"]["volts"] < round(0.9 * supply, 5)
        ):
            errors[family + "_pulse"] = "incomplete, weak or missing joint reset"
    scaled = volts
    if supply != registered.VDD:
        factor = registered.VDD / supply
        scaled = {k: array("d", (x * factor for x in values)) for k, values in volts.items()}
    rd = receiver(d)
    delay = period * d["cycles"] + d["read_delay_ps"]
    result = dict(
        useful=useful,
        cycles=d["cycles"],
        high_ps=d["high_ps"],
        read_delay_ps=d["read_delay_ps"],
        read_ps=delay,
        errors=errors,
        core=report,
        first=first,
        coverage=report["coverage"],
        quality=report["quality"],
    )
    result["tail"] = routed.quiet_tail(d, time, scaled)
    result["drivers"] = clocking.measure(d, time, volts)
    if not result["drivers"]["passed"]:
        errors["drivers"] = "clock coverage or limit failure"
    if result["tail"]["quiet_ps"] <= 0:
        errors["tail"] = "pulse at end of transient"
    try:
        result["interface"] = registered.interface_timing(d, time, scaled)
        observed, witness = registered.arrival(d, time, scaled)
        result["input"], result["input_witness"] = observed, witness
        result["launch"] = limits.launch(d["corner"], observed, period)
        if not result["launch"]["passed"]:
            errors["input"] = "negative launch margin"
    except ValueError as exc:
        errors["input"] = str(exc)
    roots = replay.roots(d)[:useful]
    ports = d["capture_q"]
    common = core.common_reads(time, volts, ports, expected[:useful], roots, supply)
    result["common_ps"] = [span(ab) for ab in common]
    result["read_candidates_ps"] = [
        round((a + b) / 2)
        for a, b in common
        if a + core.GUARD_PS <= round((a + b) / 2) <= b - core.GUARD_PS
    ]
    result["port_samples"] = [
        core.reads(time, volts, ports, [r + delay + delta for r in roots], expected[:useful], supply)
        for delta in (-core.GUARD_PS, 0, core.GUARD_PS)
    ]
    if any(row["bad_bits"] for samples in result["port_samples"] for row in samples):
        errors["read"] = "wrong or unsettled registered output"
    try:
        result["choices"] = choices(rd, time, scaled)
    except ValueError as exc:
        result["screen_error"] = str(exc)
    try:
        signals = set(d["pins"]["q"] + rd["pins"]["q"] + ports)
        half = {p: trace.edges(time, volts[p], supply / 2) for p in signals}
        stored_edges(dict(edges=half, supply_v=supply), time, volts, selected=signals)
        events = connected.observations(rd, time, scaled)
        if evidence is not None:
            evidence.update(events)
        result["output"] = capture(rd, events)
        if issue := registered.capture_failure(result["output"]):
            errors["capture"] = issue
    except ValueError as exc:
        errors["capture"] = str(exc)
    result["passed"] = not errors
    result["verdict"] = "fail" if errors else "pass"
    return result


def measure(d, work):
    """Bind an ngspice result and replayable local pin events to the generated deck."""
    if (work / "run.sp").read_text() != d["deck"]:
        raise ValueError("different circuit")
    for name, text in d["cell_files"].items():
        if (work / name).read_text() != text:
            raise ValueError(f"different cell models in {name}")
    if re.search("warning|error|aborted", (work / "run.log").read_text(), re.I):
        raise ValueError("ngspice diagnostics")
    path = work / "trace.raw"
    with path.open("rb") as f:
        version = re.search(rb"ngspice-[\d.]+", f.read(512))[0].decode()
    time, volts = trace.read_raw(path, d["source"]["stop_ps"])
    current = volts.pop("i(vdd)")
    energy = -d["supply_v"] * sum(
        (t1 - t0) * (a + b) / 2 for t0, t1, a, b in zip(time, time[1:], current, current[1:])
    )
    meta = emit.metadata(d)
    meta.pop("pins")
    evidence = {}
    result = audit(d, time, volts, evidence=evidence)
    if evidence:
        payload = (json.dumps(evidence, separators=(",", ":"), allow_nan=False) + "\n").encode()
        (work / "pins.json").write_bytes(payload)
        result["events_sha256"] = sha256(payload).hexdigest()
    return dict(
        meta,
        ngspice=version,
        samples=len(time),
        samples_sha256=trace.payload_sha256(path),
        includes_sha256={
            p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(work.glob("*.spice"))
        },
        cells=Counter(d["physical_kinds"].values()),
        energy_pj=round(energy, 6),
        **result,
    )
