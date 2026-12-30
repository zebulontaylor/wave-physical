"""Fit one two-bank pulse schedule to the four routed INT8 multipliers."""

import argparse
from collections import Counter
from dataclasses import dataclass
from itertools import product
import json
from math import ceil, floor, isfinite
import os
from pathlib import Path
import re
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

import networkx as nx

from scripts.pulse import check_pulses
from surfing.single_rail import pulse_schedule as pulse
from surfing.single_rail.generic_schedule import CAP_FF, PROBE_SLEW_PS, relay_timing
from surfing.single_rail.map import TT
from surfing.single_rail.route import OPENROAD
from surfing.wires.report import digest


GUARD = 30
UNCERTAINTY = 20
EXTRA_GUARD = 200
RELAY = re.compile(r"pe([0-3])_l([01])_\d+")
PROBE = Path(pulse.__file__).parent / "pulse_cell/probe.json"


def _proxy():
    """Use the measured X slew versus load for the static logic and product DFFs.

    Delay stays zero here. The scheduler adds separate 90% ready and 10% low
    bounds to the E and FAST paths after OpenSTA has timed the wires.
    """
    loads = sorted(map(int, json.loads(PROBE.read_text())["loads_ff"]))
    index = ", ".join(str(load / 1000) for load in loads)
    template = f"""lu_table_template(x_load) {{
        variable_1 : total_output_net_capacitance;
        index_1("{index}");
    }}
    """
    lib = pulse._proxy(CAP_FF, 60).replace("cell(pulse_relay)", template + "cell(pulse_relay)")
    for edge, field in (("rise", 4), ("fall", 5)):
        values = ", ".join(str(relay_timing(load)[field] / 1000) for load in loads)
        lib, count = re.subn(
            rf"{edge}_transition\(scalar\) {{[^}}]+}}",
            f'{edge}_transition(x_load) {{ values("{values}"); }}', lib)
        if count != 2:
            raise ValueError("unexpected pulse proxy transition tables")
    return lib


@dataclass
class Timing:
    arrivals: dict
    slews: dict
    profiles: dict
    sources: dict
    checks: dict

    def window(self, pin):
        return pulse._window([pin], (self.arrivals, self.slews, None, None))

    def clock(self, pin):
        return pulse._clock([pin], (self.arrivals, self.slews, None, None))

    def edges(self, pin):
        r0, r1, f0, f1 = self.arrivals[pin]
        return dict(rise_early_ps=floor(r0), rise_late_ps=ceil(r1),
                    fall_early_ps=floor(f0), fall_late_ps=ceil(f1))


def _parse(report):
    captures = {}
    modes = {}
    for line in report.splitlines():
        if not line.strip():
            continue
        kind, *fields = line.split()
        if kind == "capture":
            source, d = fields
            captures[source.removesuffix("/X")] = d
        elif kind == "mode":
            timing = Timing({}, {}, {}, {}, {})
            modes[fields[0]] = timing
        elif kind == "pin":
            pin, *fields = fields
            load, rise, r0, r1, fall, f0, f1 = map(float, fields)
            values = (load, rise, r0, r1, fall, f0, f1)
            if (pin in timing.profiles or not all(isfinite(x) and 0 <= x < 1e6 for x in values)
                    or r0 > r1 or f0 > f1):
                raise ValueError(f"invalid OpenSTA pin timing: {line}")
            timing.profiles[pin] = (round(load, 6), ceil(rise), ceil(fall))
            timing.arrivals[pin] = (r0, r1, f0, f1)
            # Linear 20–80% slew converted to 10–50% or 50–90% delay.
            timing.slews[pin] = (rise * 2 / 3, fall * 2 / 3)
        elif kind == "sources":
            pin, *sources = fields
            timing.sources[pin] = set(sources)
        elif kind == "constraint":
            pin, sense, edge, origin, *values = fields
            arrival, latency, margin, slack = map(float, values)
            delay = arrival - latency
            expected = (delay if sense == "min" else 10000 - delay) - margin
            key = pin, sense, edge
            if (key in timing.checks or not all(map(isfinite, (arrival, latency, margin, slack)))
                    or abs(expected - slack) > .05):
                raise ValueError(f"inconsistent capture path: {line}")
            timing.checks[key] = (origin, latency, margin)
    return modes["E"], modes["FAST"], captures


def _measure(folder, liberty):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "proxy.lib").write_text(_proxy())
        env = dict(os.environ, LIB=str(liberty), NETLIST=str(folder / "routed.v"),
                   SPEF=str(folder / "routed.spef"))
        script = Path(__file__).with_suffix(".tcl").resolve()
        run = subprocess.run(["sta", "-no_init", "-exit", script], cwd=work, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        log = folder / "pulses.log"
        log.write_text(run.stdout)
        if run.returncode or re.search(r"Error:|Warning:", run.stdout):
            raise RuntimeError(f"OpenSTA failed or issued warnings, see {log}")
        lines = (work / "annotation.rpt").read_text().splitlines()
        # Only the intentionally unused outputs of CTS dummy loads may
        # lack parasitics. All active paths require complete annotation.
        if (len(lines) < 2 or lines[0] != f"Found {len(lines)-2} unannotated drivers."
                or lines[-1] != "Found 0 partially unannotated drivers."
                or any(not re.fullmatch(r"clkload\d+/[XY]", d.strip()) for d in lines[1:-1])):
            raise ValueError(f"incomplete SPEF annotation: {lines[:8]}")
        evaluate, reset, captures = _parse(run.stdout)
        clocks = {name for name in evaluate.profiles if name.endswith("/CLK")}
        clock = check_pulses(work / "clock.rpt", clocks, UNCERTAINTY)
    return evaluate, reset, captures, clock


def _capture(pin, pe, evaluate, reset, ready, low, early_eval, early_reset):
    clock = pin.removesuffix("/D") + "/CLK"
    early, late = evaluate.arrivals[clock][:2]
    constraints = {"max": [], "min": []}
    for timing, control in ((evaluate, "eval"), (reset, "fast")):
        for edge, sense in product(("rise", "fall"), constraints):
            source, latency, margin = timing.checks[pin, sense, edge]
            if (source != f"{control}1[{pe}]" or not early - .05 <= latency <= late + .05
                    or not isfinite(margin)):
                raise ValueError(f"unexpected product timing path at {pin} from {source}")
            constraints[sense].append(ceil(margin))
    # Keep the larger Liberty check across polarities. In addition to X
    # response, allow a full 50%-to-rail interval at the far end of the wire.
    first, settled = evaluate.window(pin)
    reset_first, reset_settled = reset.window(pin)
    return dict(pin=pin, clock_early_ps=floor(early), clock_late_ps=ceil(late),
                setup_ps=max(0, *constraints["max"]), hold_ps=max(0, *constraints["min"]),
                first_ps=first - early_eval, settled_ps=settled + ready,
                reset_first_ps=reset_first - early_reset, reset_settled_ps=reset_settled + low)


def _bounds(evaluate, reset, captures):
    """Trace every control root, launch register and product DFF in the routed graph."""
    names = sorted(p[:-2] for p in evaluate.profiles if p.endswith("/X"))
    expected = {(pe, i): n for pe in range(4) for i, n in enumerate((23, 16))}
    groups = {}
    for name in names:
        match = RELAY.fullmatch(name)
        if not match:
            raise ValueError(f"unknown pulse relay {name}")
        groups[name] = tuple(map(int, match.groups()))
    if (Counter(groups.values()) != expected or len(set(captures.values())) != 64 or
            set(captures) != {name for name, (_, i) in groups.items() if i == 1}):
        raise ValueError("expected 23+16 relays and 16 distinct product endpoints per PE")
    banks, launches = [], {}
    ready = low = early_eval = early_reset = 0
    for stage in range(2):
        rows = []
        for name, (pe, i) in groups.items():
            if i != stage:
                continue
            d, e, f, x = (f"{name}/{k}" for k in ("D", "E", "FAST", "X"))
            for timing, control in ((evaluate, "eval"), (reset, "fast")):
                if (timing.sources[e] != {f"eval{i}[{pe}]"} or
                        timing.sources[f] != {f"fast{i}[{pe}]"}):
                    raise ValueError(f"wrong pulse roots at {name}")
                if stage and timing.sources[d] != {f"{control}0[{pe}]"}:
                    raise ValueError(f"unexpected data source at {d}: {timing.sources[d]}")
            if not stage:
                sources = evaluate.sources[d]
                if not sources or sources != reset.sources[d]:
                    raise ValueError(f"missing or inconsistent launch registers at {d}")
                for clock in sorted(sources):
                    q = clock.removesuffix("/CLK") + "/Q"
                    if not clock.endswith("/CLK") or (q in launches and launches[q]["pe"] != pe):
                        raise ValueError(f"unexpected shared or non-register source {clock} at {d}")
                    if q in launches:
                        continue
                    c0, c1 = evaluate.arrivals[clock][:2]
                    times = evaluate.arrivals[q]
                    _, rise, fall = evaluate.profiles[q]
                    launches[q] = dict(pe=pe, clock_early_ps=floor(c0), clock_late_ps=ceil(c1),
                                       q_early_ps=floor(min(times)), q_late_ps=ceil(max(times)),
                                       q_rise_slew_ps=rise, q_fall_slew_ps=fall,
                                       **evaluate.edges(q))
            first, settled = evaluate.window(d)
            reset_first, reset_settled = reset.window(d)
            enable, fast = evaluate.clock(e), reset.clock(f)
            row = dict(name=name, pe=pe, first_ps=first - early_eval, settled_ps=settled + ready,
                       reset_first_ps=reset_first - early_reset, reset_settled_ps=reset_settled + low,
                       eval_early_ps=enable["rise_early"], eval_late_ps=enable["rise_late"],
                       eval_fall_early_ps=enable["fall_early"], eval_fall_late_ps=enable["fall_late"],
                       eval_opening_ps=enable["opening"], eval_closing_ps=enable["closing"],
                       fast_opening_ps=fast["opening"], fast_closing_ps=fast["closing"],
                       **reset.edges(f))
            for pin, key in ((e, "eval"), (f, "fast"), (d, "d"), (x, "x")):
                load, up, down = evaluate.profiles[pin]
                row[key + "_load_ff"] = load
                row[key + "_rise_slew_ps"] = up
                row[key + "_fall_slew_ps"] = down
            rise, fall, high, clear, _, _ = relay_timing(row["x_load_ff"])
            # Same TT probe and slow-leaf allowance as generic_schedule.
            row["ready_ps"] = ceil(high + max(0, row["eval_rise_slew_ps"] - PROBE_SLEW_PS) / 2)
            row["low_ps"] = ceil(clear + max(0, row["fast_fall_slew_ps"] - PROBE_SLEW_PS) / 2)
            row["x_late_ps"] = row["eval_late_ps"] + row["ready_ps"]
            row["reset_late_ps"] = row["fall_late_ps"] + row["low_ps"]
            row["x_rise_delay_ps"], row["x_reset_delay_ps"] = ceil(rise), ceil(fall)
            if stage:
                row["capture"] = _capture(captures[name], pe, evaluate, reset,
                                          row["ready_ps"], row["low_ps"],
                                          ceil(evaluate.slews[e][0]), ceil(reset.slews[f][1]))
            else:
                row["launch_q"] = sorted(clk.removesuffix("/CLK") + "/Q" for clk in sources)
            rows.append(row)
        # The zero-delay X proxy starts at a 50% control edge. Allow an
        # early change at the beginning of that edge and use the slowest
        # X response for the late bound of every downstream path.
        ready, low = (max(r[k] for r in rows) for k in ("ready_ps", "low_ps"))
        early_eval = ceil(max(r["eval_rise_slew_ps"] for r in rows) * 2 / 3)
        early_reset = ceil(max(r["fast_fall_slew_ps"] for r in rows) * 2 / 3)
        banks.append(dict(relays=rows, x_late_ps=max(r["x_late_ps"] for r in rows),
                          reset_late_ps=max(r["reset_late_ps"] for r in rows)))
    if Counter(r["pe"] for r in launches.values()) != {pe: 16 for pe in range(4)}:
        raise ValueError("expected 16 distinct registered operands per PE")
    return banks, launches


@dataclass(frozen=True)
class Bound:
    """target - source >= delay + cycles * period, in integer ps."""

    pin: str
    check: str
    source: str
    target: str
    delay: int
    cycles: int = 0
    pad: int = 1


def _constraints(banks, width, clock_floor):
    yield Bound("clk", "clock_width", "clk", "clk", clock_floor, -1, 0)
    yield Bound("E", "source_low", "clk", "clk", width + 41, -1, 0)
    for i, bank in enumerate(banks):
        start, fast, fall = f"eval{i}", f"fast{i}", f"reset{i}"
        yield Bound(fast, "source_start", "clk", fast, 0, 0, 0)
        yield Bound(fast, "source_lead", fast, start, 50, 0, 0)
        for r in bank["relays"]:
            name = r["name"]
            limits = pulse._limits(r, bank, i == 0, i == 1, width, GUARD)
            yield Bound(name, "eval_low", start, start, limits["eval_low"], -1, 0)
            yield Bound(name, "eval_high", start, start, limits["eval_high"] - width, 0, 0)
            yield Bound(name, "fast_high", fast, fast, limits["fast_high"], 0, 0)
            yield Bound(name, "eval_rail", start, start, limits["eval_rail"] - width, 0, 0)
            yield Bound(name, "fast_rail", fast, fall, limits["fast_rail"])
            yield Bound(name, "recovery", fall, fast, limits["recovery"], -1)
            # Require FAST at 90% before E crosses 10%, and still at
            # 90% when E falls through 10%. Keep the half-supply rules too.
            lead = r["rise_late_ps"] + ceil(2 * r["fast_rise_slew_ps"] / 3) - r["eval_opening_ps"]
            trail = width + r["eval_closing_ps"] + ceil(2 * r["fast_fall_slew_ps"] / 3) - r["fall_early_ps"]
            yield Bound(name, "lead", fast, start, max(limits["lead"], lead + GUARD))
            yield Bound(name, "tail", start, fall, max(limits["tail"], trail + GUARD))
            if not i:
                yield Bound(name, "setup", "clk", start, limits["setup"] + UNCERTAINTY)
                yield Bound(name, "hold", start, "clk", limits["hold"] + UNCERTAINTY, -1)
                continue
            # Bank 1 sees both evaluation and precharge from bank 0.
            # Bound the previous reset and the next evaluation separately.
            yield Bound(name, "setup", "eval0", start, limits["setup"])
            yield Bound(name, "hold", start, "reset0", limits["hold"])
            yield Bound(name, "clear", "reset0", start, limits["clear"], -1)
            next_change = width + r["eval_closing_ps"] + GUARD - r["first_ps"]
            yield Bound(name, "next_eval", start, "eval0", next_change, -1)

            # A one must be ready and a zero cleared at the n+2 product
            # edge. Neither this reset nor the next word may arrive early.
            c = r["capture"]
            setup = c["setup_ps"] + GUARD + UNCERTAINTY - c["clock_early_ps"]
            hold = c["hold_ps"] + GUARD + UNCERTAINTY + c["clock_late_ps"]
            yield Bound(name, "capture_setup", start, "clk", c["settled_ps"] + setup, -2)
            yield Bound(name, "capture_hold", "clk", fall, hold - c["reset_first_ps"], 2)
            yield Bound(name, "capture_clear", fall, "clk", c["reset_settled_ps"] + setup, -3)
            yield Bound(name, "capture_next", "clk", start, hold - c["first_ps"], 1)


def _q_hold(banks, launches, width):
    """When time permits, close E0 even before next launch Q begins to change."""
    for row in banks[0]["relays"]:
        first = min(launches[q][edge + "_early_ps"] - ceil(2 * launches[q]["q_" + edge + "_slew_ps"] / 3)
                    for q in row["launch_q"] for edge in ("rise", "fall"))
        delay = width + row["eval_closing_ps"] + GUARD + UNCERTAINTY - first
        yield Bound(row["name"], "q_hold", "eval0", "clk", delay, -1)


def _cycles(bounds):
    """Summing the bounds around each cycle cancels all six pulse offsets."""
    graph = nx.DiGraph()
    for b in bounds:
        if not graph.has_edge(b.source, b.target):
            graph.add_edge(b.source, b.target, bounds={})
        by_slope = graph[b.source][b.target]["bounds"]
        key = b.cycles, b.pad
        if key not in by_slope or b.delay > by_slope[key].delay:
            by_slope[key] = b
    for nodes in nx.simple_cycles(graph):
        pairs = zip(nodes, nodes[1:] + nodes[:1])
        for path in product(*(graph[a][b]["bounds"].values() for a, b in pairs)):
            yield (sum(r.delay for r in path), sum(r.cycles for r in path),
                   sum(r.pad for r in path), sorted(f"{r.pin}/{r.check}" for r in path))


def _fit(bounds, period):
    minimum, critical, failures = 0, [], []
    margin = None
    for delay, cycles, pad, checks in sorted(_cycles(bounds)):
        if cycles < 0 and ceil(delay / -cycles) > minimum:
            minimum, critical = ceil(delay / -cycles), checks
        residual = delay + cycles * period
        if residual > 0:
            failures.append(dict(checks=checks, deficit_ps=residual, period_coefficient=cycles))
        if pad:
            extra = -residual // pad
            margin = extra if margin is None else min(extra, margin)
    limits = dict(min_period_ps=minimum, critical_checks=critical)
    if failures:
        if any(f["period_coefficient"] == 0 for f in failures):
            limits["min_period_ps"] = None
        return dict(**limits, passed=False, failures=failures), None
    return dict(**limits, passed=True), min(EXTRA_GUARD, margin)


def _offsets(bounds, period, margin):
    # Every shortest path on the negated bounds gives a tight lower
    # bound on the corresponding interval. Force equality by inserting
    # the reverse edge. Minimize the 92-relay FAST width first, then the
    # 64-relay width and finally both FAST leads to limit assist current.
    graph = nx.DiGraph()
    for b in bounds:
        weight = -(b.delay + b.cycles * period + margin * b.pad)
        if not graph.has_edge(b.source, b.target) or graph[b.source][b.target]["weight"] > weight:
            graph.add_edge(b.source, b.target, weight=weight)
    for end in ("reset0", "reset1", "eval0", "eval1"):
        start = "fast" + end[-1]
        shortest = nx.floyd_warshall(graph)[start][end]
        graph.add_edge(end, start, weight=-shortest)
    distances = nx.floyd_warshall(graph)
    return {k: (distances[k]["clk"] - distances["clk"][k]) // 2 for k in graph}


def check(plan):
    """Recompute guarded margins from root timings. Reject an unsafe pulse."""
    banks, period, width = plan["stages"], plan["period_ps"], plan["eval_width_ps"]
    bounds = list(_constraints(banks, width, plan["clock_width"]["min_period_ps"]))
    if plan["require_q_hold"]:
        bounds.extend(_q_hold(banks, plan["launches"], width))
    times = {"clk": 0}
    slacks = {}
    for i, bank in enumerate(banks):
        times[f"fast{i}"] = plan["phases_ps"][i]
        times[f"eval{i}"] = plan["eval_ps"][i]
        times[f"reset{i}"] = plan["phases_ps"][i] + plan["widths_ps"][i]
        for row in bank["relays"]:
            slacks[row["name"]] = {}
    if (width < 180 or not 0 <= plan["extra_guard_ps"] <= EXTRA_GUARD
            or plan["guard_ps"] != GUARD or plan["clock_uncertainty_ps"] != UNCERTAINTY):
        raise ValueError("invalid E width, guard or uncertainty")
    for b in bounds:
        slack = times[b.target] - times[b.source] - b.delay - b.cycles * period
        if slack < b.pad * plan["extra_guard_ps"]:
            raise ValueError(f"violated bound at {b.pin}/{b.check}: slack {slack} ps")
        if b.pin in slacks:
            slacks[b.pin][b.check] = slack
    return slacks


def choose(banks, launches, clock, period):
    """Fit a single repeated pulse pair per bank across all four PEs."""
    banks = [dict(bank, relays=[dict(row) for row in bank["relays"]]) for bank in banks]
    rows = {row["name"]: row for bank in banks for row in bank["relays"]}
    width = max(180, max(ceil(pulse._rail_loss(r, "eval")) + GUARD for r in rows.values()))
    bounds = list(_constraints(banks, width, clock["min_period_ps"]))
    limits, margin = _fit(bounds, period)
    plan = dict(**limits, period_ps=period, guard_ps=GUARD, eval_width_ps=width, stages=banks,
                clock_uncertainty_ps=UNCERTAINTY, clock_width=clock, launches=launches)
    if not limits["passed"]:
        return plan
    conservative = bounds + list(_q_hold(banks, launches, width))
    q_limits, q_margin = _fit(conservative, period)
    use_q = q_limits["passed"] and q_margin >= margin
    times = _offsets(conservative if use_q else bounds, period, margin)
    plan.update(extra_guard_ps=margin, require_q_hold=use_q, q_hold_min_period_ps=q_limits["min_period_ps"])
    plan.update(phases_ps=[times[f"fast{i}"] for i in range(2)],
                eval_ps=[times[f"eval{i}"] for i in range(2)],
                widths_ps=[times[f"reset{i}"] - times[f"fast{i}"] for i in range(2)])
    slacks = check(plan)
    for name, row in rows.items():
        row["slack_ps"] = slacks[name]
    for i, bank in enumerate(banks):
        bank.update(min_eval_ps=width - 20, min_leaf_ps=plan["widths_ps"][i] - 20)
        bank["min_slack_ps"] = {
            k: min(r["slack_ps"][k] for r in bank["relays"])
            for k in bank["relays"][0]["slack_ps"]}
        for row in bank["relays"]:
            row["eval_high_90_ps"] = row["slack_ps"]["eval_rail"] + GUARD
            row["fast_high_90_ps"] = row["slack_ps"]["fast_rail"] + GUARD
            row["eval_low_10_ps"] = row["slack_ps"]["eval_low"] + GUARD
            row["fast_low_10_ps"] = (period - plan["widths_ps"][i]
                                     + row["fast_opening_ps"] - row["fast_closing_ps"])
    for signal in ("eval", "fast"):
        plan[f"min_{signal}_high_90_ps"] = min(
            r["slack_ps"][signal + "_rail"] + GUARD for r in rows.values())
    # A standalone multiplier has no launch flops. The translated waveform
    # is a scalar cross-check only, never a substitute for the array bounds.
    launch = round(median((r["q_early_ps"] + r["q_late_ps"]) / 2 for r in launches.values()))
    capture = round(median((r["capture"]["clock_early_ps"] + r["capture"]["clock_late_ps"]) / 2
                           for r in banks[-1]["relays"]))
    scalar = {key: plan[key] for key in ("period_ps", "guard_ps", "eval_width_ps", "widths_ps")}
    scalar["stages"] = [{k: bank[k] for k in ("min_eval_ps", "min_leaf_ps", "x_late_ps",
                                               "reset_late_ps")} for bank in banks]
    for key in ("phases_ps", "eval_ps"):
        scalar[key] = [t - launch for t in plan[key]]
    plan.update(scalar_schedule=scalar, scalar_launch_ps=launch,
                scalar_read_ps=2 * period + capture - launch)
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", type=Path)
    parser.add_argument("--period-ps", type=int, required=True)
    args = parser.parse_args()
    if args.period_ps <= 0:
        parser.error("expected a positive clock period in ps")
    route = args.route.resolve()
    liberty = Path(os.environ.get("SKY130HD", OPENROAD / "test/sky130hd")).resolve() / TT
    evaluate, reset, captures, clock = _measure(route, liberty)
    banks, launches = _bounds(evaluate, reset, captures)
    plan = choose(banks, launches, clock, args.period_ps)
    plan["sha256"] = {p.name: digest(p) for p in
                      (route / "routed.v", route / "routed.spef", liberty, PROBE)}
    loads = sorted(map(int, json.loads(PROBE.read_text())["loads_ff"]))
    x_loads = [row["x_load_ff"] for bank in banks for row in bank["relays"]]
    plan["model"] = dict(corner="tt_025C_1v80", capture_cycles=2, data_slew_ps=18,
                         clock_slew_ps=100, control_slew_ps=24, output_load_ff=6,
                         relay_pin_cap_ff=dict(zip(("D", "E", "FAST"), CAP_FF)),
                         probe_load_ff=loads, x_load_ff=[min(x_loads), max(x_loads)],
                         extrapolated_relays=sum(not loads[0] <= x <= loads[-1] for x in x_loads))
    report = route / "pulses.json"
    report.write_text(json.dumps(plan, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print(report, {k: plan[k] for k in ("passed", "period_ps", "min_period_ps", "critical_checks")})
    if not plan["passed"]:
        print(plan["failures"][:3])
        raise SystemExit(1)
    print({k: plan[k] for k in ("eval_ps", "eval_width_ps", "phases_ps", "widths_ps",
                                "extra_guard_ps", "min_eval_high_90_ps", "min_fast_high_90_ps")})


if __name__ == "__main__":
    main()
