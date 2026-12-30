"""Drive and audit a routed single-rail design in its packed RTL port order."""

from functools import partial
import json
from math import isclose, isfinite
from pathlib import Path
import re

from surfing.tile.trace import payload_sha256, read_raw
from surfing.wires.report import digest

from . import check, fit_banks, generic_vectors, pulse_check, spice


def _words(words, width):
    if not words or any(type(word) is not int or not 0 <= word < 1 << width for word in words):
        raise ValueError(f"expected unsigned {width}-bit words")


def inventory(meta):
    """Require every relay terminal and a distinct remote port for each result bit."""
    stages = meta["stages"]
    ports = meta["output_ports"]
    if not stages or not ports or ports != [f"o{i}" for i in range(len(ports))]:
        raise ValueError("invalid banks or output order")
    if [len(stage["pulses"]) for stage in stages] != meta["relay_counts"]:
        raise ValueError("relay counts differ from the routed banks")
    probes = {"i(vdd)"}
    outputs = {}
    for bank, stage in enumerate(stages):
        if (stage["root"], stage["eval_root"]) != (f"phase{bank}", f"eval{bank}"):
            raise ValueError(f"wrong pulse roots in bank {bank}")
        bounds = ("min_leaf_ps", "min_eval_ps", "x_late_ps", "reset_late_ps")
        if any(not isfinite(stage[key]) or stage[key] <= 0 for key in bounds):
            raise ValueError(f"invalid pulse bounds in bank {bank}")
        probes.update((stage["root"], stage["eval_root"]))
        for pulse in stage["pulses"]:
            for pin in ("d", "e", "fast", "x"):
                node = f"pin_{pulse['name'].lower()}_{pin}"
                if pulse[pin] != node or node in probes:
                    raise ValueError(f"missing or aliased relay probe {node}")
                probes.add(node)
            if bank == len(stages) - 1:
                port = pulse["output"]
                if port in probes:
                    raise ValueError(f"duplicate output {port}")
                probes.add(port)
                outputs[port] = pulse["values"]
            elif "output" in pulse:
                raise ValueError("output on internal relay")
    if outputs.keys() != set(ports) or outputs != meta["outputs"]:
        raise ValueError("inconsistent physical outputs")
    expected = meta["expected_words"]
    _words(expected, len(ports))
    if len(expected) != len(meta["words"]):
        raise ValueError("missing expected words")
    for bit, port in enumerate(ports):
        if outputs[port] != [(word >> bit) & 1 for word in expected]:
            raise ValueError(f"routed relay values disagree with the reference at {port}")
    return probes


def prepare(candidate, schedule, out, words, *, interface, corner="tt", step_ps=5, threads=1):
    """Bind the proven mapping, routed SPEF and expected values to a fresh deck."""
    candidate, out = Path(candidate), Path(out)
    words = list(words)
    if not (0 < step_ps <= 5 and schedule["guard_ps"] >= 30):
        raise ValueError("use at most 5 ps steps and at least 30 ps of data guard")
    routed = spice.load_route(candidate)
    design, summary = routed[:2]
    if summary["routed"] is not True or summary["drc"] or summary["antennas"]:
        raise ValueError("expected a clean route")
    for path in (candidate / "mapped.v", candidate / "route/mapped.v"):
        if digest(path) != summary["sha256"]["mapped.v"]:
            raise ValueError("stale routed netlist")
    interface_path = candidate / "interface.json"
    interface_hash = digest(interface_path)
    if (json.loads(interface_path.read_text()) != interface
            or summary["sha256"].get("interface.json", interface_hash) != interface_hash):
        raise ValueError("interface changed since compilation")
    for key, prefix in (("inputs", "i"), ("outputs", "o")):
        ports = design[key]
        if not ports or ports != interface[key] or ports != [f"{prefix}{i}" for i in range(len(ports))]:
            raise ValueError(f"invalid {key} order")
    _words(words, len(design["inputs"]))
    counts = [bank["relays"] for bank in design["banks"]]
    if (sum(counts) != summary["cell_counts"]["pulse_relay"]
            or any(type(count) is not int or count < 1 for count in counts)):
        raise ValueError("invalid routed relay inventory")
    relay_bits = generic_vectors.expected(design, words)
    expected = generic_vectors.pack(design, relay_bits)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(f"choose a fresh output directory instead of {out}")
    meta = spice.stage(candidate, routed, schedule, out, words, relay_bits, corner, step_ps,
                       threads=threads)
    meta.update(input_ports=design["inputs"], output_ports=design["outputs"],
                relay_counts=counts, expected_words=expected, threads=threads,
                interface_sha256=interface_hash,
                route_summary_sha256=digest(candidate / "route/summary.json"))
    coupling = meta["interconnect"]["coupling_ff"]
    if coupling <= 0 or not isclose(coupling, summary["coupling_ff"], abs_tol=1e-3):
        raise ValueError("coupling differs from the routed network")
    inventory(meta)
    (out / "meta.json").write_text(json.dumps(meta, indent=2, allow_nan=False) + "\n")
    return meta


def audit(meta, time, volts, read_ps=None):
    """Check the full burst at a trained or fixed read, including repeated words."""
    _words(meta["words"], len(meta["input_ports"]))
    launches = [meta["period_ps"] * i for i in range(1, len(meta["words"]) + 1)]
    if (meta["launches_ps"] != launches
            or not (0 < meta["step_ps"] <= 5 and meta["guard_ps"] >= 30)
            or not all(isfinite(meta[key]) for key in ("period_ps", "guard_ps", "supply_v",
                                                       "area_um2", "stop_ps"))
            or meta["area_um2"] <= 0 or not all(map(isfinite, meta["launches_ps"]))
            or len(time) < 2 or time[0] != 0 or abs(time[-1] - meta["stop_ps"]) > .001
            or not all(map(isfinite, time)) or any(b <= a for a, b in zip(time, time[1:]))):
        raise ValueError("invalid transient timing or operands")
    fit_banks._validate_schedule(meta)
    probes = inventory(meta)
    if not probes.issubset(volts) or any(len(volts[pin]) != len(time)
                                        or not all(map(isfinite, volts[pin])) for pin in probes):
        raise ValueError("missing or incomplete transient samples")
    report = partial(check.report, ports=meta["output_ports"], expected_words=meta["expected_words"],
                     include_intervals=True)
    result = pulse_check.audit(meta, time, volts, read_ps, report_fn=report)
    result["passed"] = result["verdict"] == "pass"
    return result


def measure(meta, raw_path, read_ps=None):
    """Read the entire binary trace and hash its sample payload."""
    result = audit(meta, *read_raw(raw_path, meta["stop_ps"]), read_ps)
    result["samples_sha256"] = payload_sha256(raw_path)
    return result


def run(out, candidate, schedule, words, *, interface, corner="tt", step_ps=5, read_ps=None,
        threads=1):
    """Save the deck, ngspice log, trace and report even when the pulse checks fail."""
    out = Path(out)
    meta = prepare(candidate, schedule, out, words, interface=interface, corner=corner,
                   step_ps=step_ps, threads=threads)
    spice.simulate(out)
    result = measure(meta, out / "trace.raw", read_ps)
    log = (out / "run.log").read_text()
    version = re.search(r"(ngspice-\S+) done", log)
    if not version:
        raise ValueError("missing ngspice completion record")
    result.update(input_words=meta["words"], ngspice=version[1], meta_sha256=digest(out / "meta.json"))
    for key in ("corner", "step_ps", "supply_v", "temperature_c", "output_load_ff", "data_slew_ps",
                "phase_slew_ps", "sha256", "route_sha256", "route_summary_sha256", "interface_sha256"):
        result[key] = meta[key]
    (out / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result
