"""Check the shared pulse banks and all four dot products at one read time."""

from bisect import bisect_left
from math import isfinite

from surfing.tile.trace import payload_sha256, read_raw

from . import check, pulse_check, tile_vectors


def inventory(meta):
    """Require a separate D, E, FAST and X probe on every relay and all remote ports."""
    stages = meta["stages"]
    if not stages:
        raise ValueError("expected at least one tile bank")
    probes = {"i(vdd)"}
    outputs = {}
    for bank, stage in enumerate(stages):
        final = bank == len(stages) - 1
        if (stage["root"], stage["eval_root"]) != (f"phase{bank}", f"eval{bank}"):
            raise ValueError("incorrect tile pulse roots")
        bounds = ("min_leaf_ps", "min_eval_ps", "x_late_ps", "reset_late_ps")
        if any(not isfinite(stage[key]) or stage[key] <= 0 for key in bounds):
            raise ValueError(f"invalid pulse bounds in bank {bank}")
        probes.update((stage["root"], stage["eval_root"]))
        pulses = stage["pulses"]
        # Each dot contributes the same cut. Only the final bank has a
        # fixed size because each product drives ten separate output wires.
        count = 10 if final else len(pulses) // 4
        if not count or len(pulses) != 4 * count:
            raise ValueError(f"wrong relay count in bank {bank}")
        for product in range(4):
            group = [p for p in pulses if p["name"].startswith(f"d{product}_l{bank}_")]
            if len(group) != count:
                raise ValueError(f"wrong relay count in bank {bank}, product {product}")
            ports = {f"sums{10 * product + bit}" for bit in range(10)}
            for pulse in group:
                for pin in ("d", "e", "fast", "x"):
                    node = f"pin_{pulse['name']}_{pin}"
                    if pulse[pin] != node or node in probes:
                        raise ValueError(f"missing or aliased relay probe {node}")
                    probes.add(node)
                if final:
                    port = pulse["output"]
                    if port in probes or port not in ports:
                        raise ValueError(f"unexpected tile output {port}")
                    probes.add(port)
                    outputs[port] = pulse["values"]
                elif "output" in pulse:
                    raise ValueError("output on internal relay")
    if meta["outputs"] != outputs:
        raise ValueError("inconsistent tile outputs")
    return probes


def _read(time, volts, stamp, supply):
    """Sample both sides of the fixed read at the remote end of every output wire."""
    index = bisect_left(time, stamp)
    if not 0 < index < len(time):
        return [None] * 4
    values = []
    for product in range(4):
        value = 0
        for bit in range(10):
            trace = volts[f"sums{10 * product + bit}"]
            before, after = trace[index - 1], trace[index]
            if min(before, after) >= .9 * supply:
                value |= 1 << bit
            elif max(before, after) > .1 * supply:
                value = None
                break
        values.append(value)
    return values


def _report(meta, time, volts, read_ps, read_bands, summaries, errors, diagnostics, fail):
    # The shared report intersects all receiver bands and integrates VDD over
    # occupied periods. The tile has four sums per launch instead of one dot.
    timing = {key: value for key, value in meta.items() if key != "words"}
    result = check.report(timing, time, volts, read_ps, read_bands, summaries, errors,
                          diagnostics, fail)
    expected = [tile_vectors.sums(word) for word in meta["words"]]
    observed = []
    if result["read_ps"] is not None:
        for i, launch in enumerate(meta["launches_ps"]):
            actual = _read(time, volts, launch + result["read_ps"], meta["supply_v"])
            observed.append(actual)
            if actual != expected[i]:
                fail("output", None, i, f"expected {expected[i]}, read {actual}")
    if result["occupied_pj"] is None:
        fail("energy", "i(vdd)", None, "no complete occupied launch period")
    result.update(expected_words=expected, observed_words=observed, errors=dict(errors),
                  verdict="fail" if errors else "pass")
    return result


def audit(meta, time, volts, read_ps=None):
    """Train a common read delay or check a fixed delay on every launch."""
    words, launches = meta["words"], meta["launches_ps"]
    if (len(words) != len(launches)
            or any(type(word) is not int or not 0 <= word < 1 << 64 for word in words)):
        raise ValueError("invalid tile operands")
    if not (meta["guard_ps"] >= 30 and 0 < meta["step_ps"] <= 5):
        raise ValueError("tile requires a 30 ps data guard and at most 5 ps steps")
    if (not all(isfinite(meta[k]) for k in ("period_ps", "guard_ps", "step_ps", "supply_v",
                                            "area_um2", "stop_ps"))
            or not all(map(isfinite, launches)) or meta["area_um2"] <= 0
            or len(time) < 2 or time[0] != 0 or abs(time[-1] - meta["stop_ps"]) > .001
            or not all(map(isfinite, time)) or any(b <= a for a, b in zip(time, time[1:]))):
        raise ValueError("invalid tile timing or transient")
    probes = inventory(meta)
    if not probes.issubset(volts) or any(len(volts[pin]) != len(time)
                                        or not all(map(isfinite, volts[pin])) for pin in probes):
        raise ValueError("missing or incomplete tile samples")
    return pulse_check.audit(meta, time, volts, read_ps, report_fn=_report)


def measure(meta, raw_path, read_ps=None):
    """Bind the tile audit to the complete native ngspice transient."""
    result = audit(meta, *read_raw(raw_path, meta["stop_ps"]), read_ps)
    result["samples_sha256"] = payload_sha256(raw_path)
    return result
