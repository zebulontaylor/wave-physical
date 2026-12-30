"""Measure launch and result timing on the actual register clock pins."""

from collections import defaultdict
import json
from math import ceil
from pathlib import Path

from surfing.tile import run
from surfing.tile.measure import span
from surfing.tile.trace import edges, events, read_raw, rising, widths
from surfing.reference.measure import band, energy


def transitions(trace):
    return sorted((t, bit) for bit, key in enumerate(("fall_ps", "rise_ps"))
                  for t in trace[key])


def slews(time, volts, vdd):
    """Require each 20% crossing to pair with one 80% crossing."""
    low, mid, high = (edges(time, volts, level*vdd) for level in (.2, .5, .8))
    result = []
    for key, start, stop in (("rise_ps", low, high), ("fall_ps", high, low)):
        for a, b, c in zip(start[key], mid[key], stop[key], strict=True):
            if not a < b < c:
                raise ValueError(f"unpaired {key} crossings at {a}, {b}, {c} ps")
            result.append(c-a)
    return result


def check_changes(pin, trace, levels, starts, reads):
    """Ignore the initial DC solution of unreset flops through their first sample."""
    changes = [(t, bit) for t, bit in transitions(trace) if t > reads[0]]
    expected = [(starts[i], reads[i], v) for i, v in enumerate(levels)
                if i and levels[i-1] != v]
    if len(changes) != len(expected):
        raise ValueError(f"{pin} expected {len(expected)} edges, saw {changes}")
    delays = []
    for (t, bit), (start, end, want) in zip(changes, expected):
        if bit != want or not start < t < end:
            raise ValueError(f"{pin} changed to {bit} at {t}, expected {want} in ({start}, {end})")
        delays.append(t-start)
    return delays


def budgets(period, limits):
    full, half = ceil(5+period/1000), ceil(5+period/2000)
    return dict(setup=limits["setup_rising"]+20+2*full,
                hold=limits["hold_rising"]+20+full,
                input_setup=limits["setup_rising"]+20+full,
                input_hold=limits["hold_rising"]+20+full,
                clock_high=limits["min_high"]+20+half,
                clock_low=limits["min_low"]+20+half,
                tx_lead=20, tx_trail=20+full)


def measure(d, dest):
    """Check the pulse graph and both DFF banks, including startup and drain."""
    log = (dest / "run.log").read_text().lower()
    if any(s in log for s in ("warning", "error", "aborted")):
        raise ValueError(f"ngspice diagnostic in {dest}")
    result = run.measure(d, dest, check_storage=False)
    source = d["source"]
    words, period = source["words"], source["period_ps"]
    useful, vdd = d["useful"], d["supply_v"]
    tree = d["clock"]
    time, signals = read_raw(dest / "trace.raw", source["stop_ps"])
    traces = result["edges"]
    drivers = [f"b{k}_src" for k in range(len(tree["drivers"]))]
    for pin in [*d["static"], *tree["leaves"], *drivers, *d["pins"]["leaves"][0]]:
        traces[pin] = edges(time, signals[pin], vdd/2)
    for pin in [*d["static"], *d["pins"]["q"]]:
        traces[pin].update(start_v=round(signals[pin][0], 5), end_v=round(signals[pin][-1], 5))
    roots = rising(traces["clk"])
    if widths(traces["clk"]) != [period/2]*len(roots):
        raise ValueError("unexpected root duty")
    clear = signals["clear"]
    if (clear[0] < .9*vdd or transitions(traces["clear"]) != [(115, 0)]
            or any(signals[q][0] > .1*vdd for q in d["pins"]["q"])):
        raise ValueError("receiver failed to clear")
    if (len(roots) != useful+2 or words[-2:] != [words[-3]]*2):
        raise ValueError("expected two clocks with the last input held")
    metrics = defaultdict(list)
    reads = [r+.9*period for r in roots]
    for node in [*tree["leaves"], *drivers]:
        trace = traces[node]
        if len(rising(trace)) != len(roots):
            raise ValueError(f"missing or extra pulses on {node}")
        if node in drivers:
            leaf = tree["drivers"][drivers.index(node)]
            times = rising(traces[leaf])
            metrics["spine_buffer"].extend(t-r for t, r in zip(rising(trace), times))
        else:
            metrics["clock_latency"].extend(t-r for t, r in zip(rising(trace), roots))
            metrics["clock_slew"].extend(slews(time, signals[node], vdd))
            metrics["clock_high"].extend(widths(trace))
            metrics["clock_low"].extend(t-r for t, r in zip(rising(trace)[1:], trace["fall_ps"]))

    capture = [dict(launch=i, launch_root_ps=roots[i], capture_root_ps=roots[i+2],
                    q_read_ps=reads[i+2], actual=0, q_settled_after_root_ps=0)
               for i in range(useful)]
    expected = [run.graph.reference(d["name"], w) for w in words[:useful]]
    for bank, dp, qp, values in (("launch", "ext", "d", words),
                                 ("capture", "q", "out", [0, 0, *expected])):
        for bit, node in enumerate(tree[bank]):
            din, q = f"{dp}{bit}", f"{qp}{bit}"
            levels = [w >> bit & 1 for w in values]
            clocks = rising(traces[node])
            metrics["data_slew"].extend(slews(time, signals[din], vdd))
            changes = check_changes(q, traces[q], levels, clocks, reads)
            metrics[bank+"_cq"].extend(changes)
            if bank == "capture":
                if any(t <= clocks[0] for t, _ in transitions(traces[din])):
                    raise ValueError(f"{din} changed before its first clock")
                # Each SR change must follow a valid rail and precede its own DFF edge.
                pulses = events(d["pins"]["outputs"][bit], traces)
                changes = check_changes(din, traces[din], levels,
                                        [0, 0, *(e[0] for e in pulses[:useful])], clocks)
                metrics["rx_delay"].extend(changes)
                if band(time, signals[din], clocks[0], vdd)[2] < clocks[1]:
                    raise ValueError(f"{din} unstable during startup")
            else:
                lead = period//5 if tree["cells_and_wires"] else period//2
                driven = [(roots[k]-lead, value) for k, value in enumerate(levels)
                          if k and levels[k-1] != value]
                if transitions(traces[din]) != driven:
                    raise ValueError(f"{din} does not follow the input schedule")
                active = transitions(edges(time, signals[f"f{bit}"], .1*vdd))
                if [e[1] for e in active] != [1, 0]*len(roots):
                    raise ValueError(f"unexpected TX pulse count on f{bit}")
            for i, (edge, want, read) in enumerate(zip(clocks, levels, reads, strict=True)):
                if not roots[i] <= edge < read:
                    raise ValueError(f"clock {node} outside cycle {i}")
                dval, before, after = band(time, signals[din], edge, vdd)
                qval, settled, until = band(time, signals[q], read, vdd)
                if dval != want or qval != want:
                    raise ValueError(f"{q} cycle {i}: D={dval}, Q={qval}, expected {want}")
                prefix = "input_" if bank == "launch" else ""
                metrics[prefix+"setup"].append(edge-before)
                metrics[prefix+"hold"].append(after-edge)
                if bank == "launch":
                    start, stop = active[2*i][0], active[2*i+1][0]
                    metrics["tx_lead"].append(start-settled)
                    metrics["tx_trail"].append(until-stop)
                elif i >= 2:
                    row = capture[i-2]
                    row["actual"] |= qval << bit
                    row["q_settled_after_root_ps"] = max(row["q_settled_after_root_ps"],
                                                        round(settled-roots[i], 3))
    if [row["actual"] for row in capture] != expected:
        raise ValueError("wrong output register word")

    key = d["corner"] + ("_tree" if tree["cells_and_wires"] else "")
    limits = json.loads((Path(__file__).parent / "limits.json").read_text())[key]
    for kind in ("clock", "data"):
        values = metrics[kind+"_slew"]
        if min(values) < limits["min_slew_ps"] or max(values) > limits["max_"+kind+"_slew_ps"]:
            raise ValueError(f"{kind} slew outside Liberty screen: {span(values)}")
    checks = budgets(period, limits)
    slack = {k:round(min(metrics[k])-v, 3) for k, v in checks.items()}
    if min(slack.values()) < 0:
        raise ValueError(f"negative timing margin in ps: {slack}")
    power = energy(time, signals["i(vdd)"], vdd, roots + [roots[-1]+period])
    power["after_last_period_pj"] = power["root_intervals_pj"].pop()
    if d["name"] == "tile":
        # Match reference/measure.py's per-word minima across all result bits.
        # The bank loop above recorded each bit's edges, including two startup clocks.
        for i, row in enumerate(capture, start=2):
            row["d_pre_ps"] = round(min(metrics["setup"][i::len(roots)]), 3)
            row["d_post_ps"] = round(min(metrics["hold"][i::len(roots)]), 3)
        power["clocked_burst_pj"] = round(sum(power["root_intervals_pj"]), 6)
    result.update(useful=useful, capture_cycles=2, limits=limits, clock=tree,
                  measured_ps={k:span(v) for k, v in metrics.items() if v},
                  budget_ps=checks, worst_slack_ps=slack, capture=capture,
                  **power)
    return result
