"""Screen a routed pulse schedule across SKY130 HD cell corners and wire RC scales.

From wave-physical, pass a mapped directory and a fresh output directory.
Use --tt-burst to remeasure a saved fixed read. With --transient, replay
the same schedule and read at the requested transistor corners.

For the 1,258 ps experiment, extract evidence/carry5.tar.xz into "$v".
Pass the archived near_ns trial to run all three device corners.

python3 -B -m surfing.single_rail.corners "$v" "$w/run" \
    --trial surfing/single_rail/evidence/near_ns/p1258e140.json --transient tt ff ss

The program writes static.json and transients.json before returning 1
for a failed transistor check. Compare the reports with the compact
record in evidence/estimates/corners.json.
"""

import argparse
from dataclasses import dataclass
import json
from math import ceil, floor, isfinite
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from surfing.tile.run import CORNERS
from surfing.tile.trace import edges, payload_sha256, read_raw
from surfing.wires.report import digest

from . import check, evidence, pulse_schedule, route


LIBRARIES = {
    "tt": "sky130_fd_sc_hd__tt_025C_1v80.lib",
    "ff": "sky130_fd_sc_hd__ff_n40C_1v95.lib",
    "ss": "sky130_fd_sc_hd__ss_n40C_1v40.lib",
}
CAP_FF = (1.4, 1.4, 3.4)
PROBE = Path(__file__).with_name("pulse_cell") / "probe.json"
ROOT_GAP_PS = 41
LEAD_PS = 20


def read(path):
    return json.loads(path.read_text())


def scale_spef(text, factor):
    """Scale wire R and both types of wire C, preserving the original pin loads."""
    if not isfinite(factor) or factor <= 0:
        raise ValueError("expected a positive RC scale")
    section = None
    lines = []
    for line in text.splitlines():
        fields = line.split()
        if fields and fields[0].startswith("*") and not fields[0][1:].isdigit():
            section = fields[0]
        if fields and (section in ("*CAP", "*RES") and fields[0].isdigit()
                       or fields[0] == "*D_NET"):
            fields[-1] = f"{float(fields[-1]) * factor:.12g}"
            line = " ".join(fields)
        lines.append(line)
    return "\n".join(lines) + "\n"


def buffer_delays(library):
    """Use a 10 fF HD clock buffer as a proxy for corner-dependent device speed."""
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "buffer.v").write_text(
            "module ref(input i, output o); sky130_fd_sc_hd__clkbuf_4 b(.A(i),.X(o)); endmodule\n")
        (folder / "ref.tcl").write_text("""read_liberty $::env(SR_LIB)
read_verilog buffer.v
link_design ref
create_clock -name origin -period 10
set_input_delay 0 -clock origin [all_inputs]
set_input_transition 0.024 [all_inputs]
set_load 0.010 [all_outputs]
report_checks -unconstrained -path_delay min_max > /dev/null
set pin [get_pins b/X]
puts "reference [get_property $pin arrival_max_rise] [get_property $pin arrival_max_fall]"
""")
        proc = subprocess.run(["sta", "-no_init", "-exit", "ref.tcl"], cwd=folder,
                              env=dict(os.environ, SR_LIB=str(library.resolve())), text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if proc.returncode or "Warning:" in proc.stdout or "Error:" in proc.stdout:
        raise RuntimeError(proc.stdout[:2000])
    line, = [line for line in proc.stdout.splitlines() if line.startswith("reference ")]
    rise, fall = (float(v) * 1000 for v in line.split()[1:])
    if not all(isfinite(v) and v > 0 for v in (rise, fall)):
        raise ValueError("invalid reference buffer delays")
    return rise, fall


def proxy(probe, reference, corner):
    """Scale isolated TT response times by the matching buffer transition.

    The 15 fF probe estimates late X and reset. Allow an immediate departure
    for early paths. The HD buffer is a speed proxy, not a relay model.
    """
    rise, fall = (delay / tt for delay, tt in zip(corner, reference, strict=True))
    pulses = [p for p in probe["loads_ff"]["15"]["slots"] if "ready_ps" in p]
    timing = dict(cap_ff=CAP_FF, x_early_ps=0, reset_early_ps=0,
                  x_late_ps=ceil(max(p["ready_ps"] for p in pulses) * rise),
                  reset_late_ps=ceil(max(p["low_ps"] for p in pulses) * fall),
                  slew_ps=ceil(max(max(p["rise_slew_ps"] * rise, p["fall_slew_ps"] * fall)
                                   for p in pulses)))
    return timing, ceil(probe["eval_width_ps"] * rise)


@dataclass(frozen=True)
class Constraint:
    """Require target - source >= delay_ps - periods * period_ps."""

    source: str
    target: str
    delay_ps: int
    periods: int
    check: str
    relay: str
    case: str

    def slack(self, offsets, period):
        return offsets[self.target] - offsets[self.source] - self.delay_ps + self.periods * period


def constraints(banks, case, guard, width, jitter, variation, stages=None):
    """Compare arrivals at the same relay. Each independent root edge can move by ±jitter."""
    edges = []
    for i, bank in enumerate(banks):
        ev, fast, end = f"E{i}", f"F{i}", f"Z{i}"
        previous = f"E{i-1}" if i else "launch"
        reset = f"Z{i-1}" if i else "launch"
        # The transient checker uses shared deadlines, including for zeros.
        if stages is None:
            valid = ceil(bank["x_late_ps"] * (1 + variation))
            recovery = ceil(bank["reset_late_ps"] * (1 + variation))
        else:
            valid = stages[i]["x_late_ps"]
            recovery = stages[i]["reset_late_ps"]
        for pin in bank["relays"]:
            def early(key):
                return floor(pin[key] * (1 - variation))

            def late(key):
                return ceil(pin[key] * (1 + variation))

            def add(source, target, delay, label, periods=0):
                edges.append(Constraint(source, target, delay + 2 * jitter, periods,
                                        label, pin["name"], case))

            opening = early("eval_opening_ps")
            closing = width + late("eval_closing_ps")
            add(previous, ev, late("settled_ps") + guard - opening, "setup")
            add(ev, reset, closing + guard - early("reset_first_ps"), "hold", int(not i))
            if i:
                add(reset, ev, late("reset_settled_ps") + guard - opening, "clear", 1)
            add(fast, ev, late("rise_late_ps") + LEAD_PS - early("eval_early_ps"), "lead")
            add(fast, ev, late("fast_opening_ps") + 1 - opening, "opening")
            add(ev, end, width + late("eval_fall_late_ps") + LEAD_PS - early("fall_early_ps"),
                "trail")
            add(ev, end, closing + guard - early("fall_early_ps"), "tail")
            add(ev, end, valid + guard + 1 - early("fall_early_ps"), "valid")
            # The deadline is relative to the same E rise as the leaf delay.
            edges.append(Constraint(ev, ev, late("eval_opening_ps") + 1 - valid - guard,
                                    0, "eval_before_valid", pin["name"], case))
            add(end, fast, recovery + guard - early("fast_opening_ps"), "reset", 1)
            add(end, fast, late("fast_closing_ps") + guard - early("fast_opening_ps"),
                "fast_low", 1)
            add(ev, ev, closing + guard - opening, "eval_low", 1)
            if i == len(banks) - 1:
                add(ev, "read", valid + guard + check.READ_GUARD_PS, "read_setup")
                add("read", end, check.READ_GUARD_PS - early("fall_early_ps"), "read_hold")
        # Independent jitter on two source edges also shortens the low gap.
        edges.extend([
            Constraint("launch", fast, 0, 0, "phase", fast, case),
            Constraint(fast, ev, 1 + 2 * jitter, 0, "advance", fast, case),
            Constraint(ev, end, width + 1 + 2 * jitter, 0, "pulse_nesting", ev, case),
            Constraint(fast, end, ROOT_GAP_PS + 2 * jitter, 0, "fast_source", fast, case),
            Constraint(end, fast, ROOT_GAP_PS + 2 * jitter, 1, "fast_source_low", fast, case),
            Constraint(ev, ev, ROOT_GAP_PS + 2 * jitter - width, 0, "eval_source", ev, case),
            Constraint(ev, ev, width + ROOT_GAP_PS + 2 * jitter, 1, "eval_source_low", ev, case),
        ])
    return edges


def offsets(schedule, read_ps):
    points = {"launch": 0, "read": read_ps}
    for i, (ev, fast, width) in enumerate(zip(schedule["eval_ps"], schedule["phases_ps"],
                                            schedule["widths_ps"], strict=True)):
        points.update({f"E{i}": ev, f"F{i}": fast, f"Z{i}": fast + width})
    return points


def summarize(edges, points, period):
    """Keep the limiting relay and count of missed checks for every constraint."""
    result = {}
    for edge in edges:
        slack = round(edge.slack(points, period), 3)
        entry = result.setdefault(edge.check, dict(worst_ps=slack, failures=0,
                                                   relay=edge.relay, case=edge.case))
        if slack < entry["worst_ps"]:
            entry.update(worst_ps=slack, relay=edge.relay, case=edge.case)
        if slack < 0:
            entry["failures"] += 1
    return result


def solve(edges):
    """Find the shortest integer period by testing for positive constraint cycles."""
    nodes = {edge.source for edge in edges} | {edge.target for edge in edges}
    # Only the tightest edge with a given launch distance can limit a schedule.
    tightest = {}
    for edge in edges:
        key = edge.source, edge.target, edge.periods
        if key not in tightest or edge.delay_ps > tightest[key].delay_ps:
            tightest[key] = edge

    def feasible(period):
        points = dict.fromkeys(nodes, 0)
        for _ in nodes:
            changed = False
            for edge in tightest.values():
                slack = edge.slack(points, period)
                if slack < 0:
                    points[edge.target] -= slack
                    changed = True
            if not changed:
                return {node: value - points["launch"] for node, value in points.items()}
        return None

    low, high = 0, 1
    while feasible(high) is None:
        high *= 2
        if high > 1 << 30:
            raise ValueError("inconsistent pulse constraints")
    while low + 1 < high:
        middle = (low + high) // 2
        if feasible(middle) is None:
            low = middle
        else:
            high = middle
    return high, feasible(high)


def retime(cases, guard, jitter, variation):
    """Find a period lower bound and test the separate 20 ps leaf-width policy.

    The policy is independent of period. A leaf width loss greater than
    20 ps prevents qualification at any period under the same assumptions.
    """
    width = max(ROOT_GAP_PS + 2 * jitter,
                max(ceil(case["min_eval_ps"] * (1 + variation) + 2 * jitter
                         + pin["eval_late_ps"] * (1 + variation)
                         - pin["eval_fall_early_ps"] * (1 - variation))
                    for case in cases for bank in case["banks"] for pin in bank["relays"]))
    edges = [edge for case in cases for edge in constraints(
        case["banks"], case["name"], guard, width, jitter, variation)]
    period, points = solve(edges)
    widths = []
    for case in cases:
        for bank in case["banks"]:
            for pin in bank["relays"]:
                for label, opening, closing in (
                        ("eval_width", "eval_late_ps", "eval_fall_early_ps"),
                        ("fast_width", "rise_late_ps", "fall_early_ps")):
                    loss = ceil(pin[opening] * (1 + variation) - pin[closing] * (1 - variation))
                    widths.append(Constraint("launch", "launch", loss + 2 * jitter - 20, 0,
                                             label, pin["name"], case["name"]))
    policy = summarize(widths, points, period)
    return dict(period_ps=period, eval_width_ps=width, offsets_ps=points,
                limiting_checks=summarize(edges, points, period), width_policy=policy,
                passes_width_policy=all(not row["failures"] for row in policy.values()))


def fixed(case, schedule, read_ps, jitter, variation):
    """Evaluate the original waveform, including its saved pulse width and deadline tests."""
    period, width = schedule["period_ps"], schedule["eval_width_ps"]
    points = offsets(schedule, read_ps)
    edges = constraints(case["banks"], case["name"], schedule["guard_ps"], width, jitter,
                        variation, schedule["stages"])
    for i, (bank, stage) in enumerate(zip(case["banks"], schedule["stages"], strict=True)):
        for pin in bank["relays"]:
            for label, opening, closing, minimum, source, target, duration in (
                    ("eval_width", "eval_late_ps", "eval_fall_early_ps",
                     stage["min_eval_ps"], f"E{i}", f"E{i}", width),
                    ("fast_width", "rise_late_ps", "fall_early_ps",
                     stage["min_leaf_ps"], f"F{i}", f"Z{i}", 0)):
                required = ceil(minimum + pin[opening] * (1 + variation)
                                - pin[closing] * (1 - variation) + 2 * jitter - duration)
                edges.append(Constraint(source, target, required, 0, label, pin["name"], case["name"]))
            for key in ("x_late_ps", "reset_late_ps"):
                delay = ceil(pin[key] * (1 + variation)) - stage[key]
                edges.append(Constraint("launch", "launch", delay, 0, key, pin["name"], case["name"]))
            # The fixed trial uses its calibrated minimum pulse width. Keep
            # the independent isolated-probe assumption visible as well.
            required = ceil(case["min_eval_ps"] * (1 + variation) + pin["eval_late_ps"] * (1 + variation)
                            - pin["eval_fall_early_ps"] * (1 - variation) + 2 * jitter - width)
            edges.append(Constraint("launch", "launch", required, 0, "proxy_aperture",
                                    pin["name"], case["name"]))
    checks = summarize(edges, points, period)
    return dict(passes=all(not c["failures"] for c in checks.values()), checks=checks,
                passes_calibrated_width=all(not c["failures"] for key, c in checks.items()
                                            if key != "proxy_aperture"))


def screen(variant, out, libdir, schedule=None, read_ps=None, *, rc=(0.8, 1, 1.2),
           jitter_ps=10, variation=0.05):
    """Time every relay in each Liberty and RC case using the original routed netlist."""
    summary, parts = evidence.inventory(variant)
    if "pulse" not in parts:
        raise ValueError("expected a pulsed relay design")
    if not (0 <= jitter_ps and 0 <= variation < 1 and 1 in rc
            and len({f"{factor:g}" for factor in rc}) == len(rc)):
        raise ValueError("invalid jitter, variation or RC scales")
    if (schedule is None) != (read_ps is None) or (
            read_ps is not None and not (isfinite(read_ps) and read_ps > 0)):
        raise ValueError("supply both a fixed schedule and positive read delay")
    if schedule and schedule.get("calibration", {}).get("route_sha256", summary["sha256"]) != summary["sha256"]:
        raise ValueError("schedule belongs to a different route")
    libraries = {key: libdir / name for key, name in LIBRARIES.items()}
    hashes = {key: digest(path) for key, path in libraries.items()}
    if hashes["tt"] != summary["platform_sha256"][LIBRARIES["tt"]]:
        raise ValueError("TT library differs from the route")
    probe = read(PROBE)
    if probe["cell_sha256"] != summary["sha256"]["pulse_relay.spice"]:
        raise ValueError("relay differs from the isolated TT probe")
    out.mkdir(parents=True)
    spef = variant / "route/design.spef"
    wires = {}
    for factor in rc:
        path = spef if factor == 1 else out / f"rc{factor:g}.spef"
        if factor != 1:
            path.write_text(scale_spef(spef.read_text(), factor))
        wires[factor] = path
    delays = {key: buffer_delays(path) for key, path in libraries.items()}
    guard = schedule["guard_ps"] if schedule else 30
    result = dict(route_sha256=summary["sha256"], probe_sha256=digest(PROBE),
                  sta=subprocess.check_output(["sta", "-version"], text=True).strip(),
                  model=dict(relay="15 fF TT probe scaled by 10 fF clkbuf_4 delays",
                             probe_eval_ps=probe["eval_width_ps"], probe_fast_lead_ps=probe["fast_lead_ps"],
                             leaf_width_loss_limit_ps=20,
                             period_model="lower bound before leaf width policy",
                             wire_rc=list(rc), jitter_ps=jitter_ps, variation=variation,
                             jitter_model="independent edge errors including launch and read",
                             variation_model="scale early and late arrivals by 1 minus and plus variation",
                             guard_ps=guard, read_guard_ps=check.READ_GUARD_PS),
                  fixed_schedule=schedule, fixed_read_ps=read_ps, corners={})
    cases = []
    for name, library in libraries.items():
        params, aperture = proxy(probe, delays["tt"], delays[name])
        voltage, temp = CORNERS[name][:2]
        entry = dict(liberty=library.name, sha256=hashes[name], supply_v=voltage,
                     temperature_c=temp, clkbuf_ps=delays[name], proxy=params,
                     min_eval_ps=aperture, rc={})
        result["corners"][name] = entry
        for factor, path in wires.items():
            bounds = pulse_schedule.estimate(variant / "design.json", library, path,
                                             paired=True, **params)
            if sum(len(b["relays"]) for b in bounds) != parts["pulse"]["cells"]:
                raise ValueError("incomplete per-relay timing")
            case = dict(name=f"{name}/rc{factor:g}", min_eval_ps=aperture, banks=bounds)
            cases.append(case)
            row = dict(spef_sha256=digest(path), banks=bounds,
                       retimed=retime([case], guard, 0, 0))
            if schedule:
                row["fixed"] = fixed(case, schedule, read_ps, 0, 0)
                row["fixed_stressed"] = fixed(case, schedule, read_ps, jitter_ps, variation)
            entry["rc"][f"{factor:g}"] = row
        current = [case for case in cases if case["name"].startswith(name + "/")]
        nominal = [case for case in current if case["name"].endswith("/rc1")]
        entry["retimed_jitter_only"] = retime(nominal, guard, jitter_ps, 0)
        entry["retimed_variation_only"] = retime(nominal, guard, 0, variation)
        entry["retimed_rc_only"] = retime(current, guard, 0, 0)
        entry["retimed_all_rc"] = retime(current, guard, jitter_ps, variation)
        print(name, "nominal", entry["rc"]["1"]["retimed"]["period_ps"], "ps",
              "all RC with jitter and variation", entry["retimed_all_rc"]["period_ps"], "ps", flush=True)
    result["common_nominal_rc"] = retime([c for c in cases if c["name"].endswith("/rc1")],
                                        guard, 0, 0)
    result["common_all_rc"] = retime(cases, guard, jitter_ps, variation)
    route.write_json(out / "static.json", result)
    return result


def saved_tt(variant, schedule, read_ps, folder):
    """Rebuild a saved TT deck and recheck the waveform without running ngspice."""
    from . import __main__ as dot, tile_run, tile_vectors

    meta = read(folder / "meta.json")
    if len(meta["outputs"]) == 40:
        rows = [(word, tile_vectors.sums(word)) for word in meta["words"]]
        report = tile_run.burst(variant, schedule, folder, rows, read_ps, reuse=True)
    else:
        rows = [(word, check.dot4(word)) for word in meta["words"]]
        report = dot.burst(variant, schedule, folder, rows, read_ps, meta["step_ps"], True)
    return dict(words=meta["words"], report=report)


def transients(variant, out, schedule, read_ps, corners, words, step_ps, measure_only):
    """Run the identical input sequence, pulse roots and read at each device corner."""
    from . import stress

    if len(read(variant / "design.json")["inputs"]) != 32:
        raise ValueError("the fixed corner transient requires a single 32-bit dot")
    words = words or stress.DIRECTED[:4]
    reports = {}
    for name in corners:
        report = stress.run(variant, out / name, schedule, read_ps, words,
                            corner=name, step_ps=step_ps, measure_only=measure_only)
        report.update(temperature_c=CORNERS[name][1])
        reports[name] = report
        print(name, report["verdict"], report["errors"], flush=True)
    return dict(words=list(words), schedule=schedule, read_ps=read_ps, corners=reports)


def leaf_crossings(folder, report):
    """Count leaf transitions even when a missing pulse prevents a D audit."""
    raw = folder / "trace.raw"
    meta = read(folder / "meta.json")
    if payload_sha256(raw) != report["samples_sha256"]:
        raise ValueError("transient samples changed")
    time, volts = read_raw(raw, meta["stop_ps"])
    rows = []
    for stage in meta["stages"]:
        row = {}
        for control in ("fast", "e"):
            pins = [pulse[control] for pulse in stage["pulses"]]
            counts = [[len(edges(time, volts[pin], fraction * meta["supply_v"])["rise_ps"])
                       for fraction in (0.1, 0.5, 0.9)] for pin in pins]
            row[control] = dict(leaves=len(pins), peak_v=round(max(max(volts[p]) for p in pins), 6),
                                min_rises=[min(values) for values in zip(*counts)],
                                max_rises=[max(values) for values in zip(*counts)])
        rows.append(row)
    return rows


def compact(static, measured, out):
    """Keep the limiting relay of each check and all transistor failure details."""
    if (static["fixed_schedule"] != measured["schedule"]
            or static["fixed_read_ps"] != measured["read_ps"]):
        raise ValueError("static and measured schedules or reads differ")

    def timing(plan):
        limits = plan["limiting_checks"]
        return dict(period_ps=plan["period_ps"], eval_width_ps=plan["eval_width_ps"],
                    offsets_ps=plan["offsets_ps"], width_policy=plan["width_policy"],
                    passes_width_policy=plan["passes_width_policy"],
                    limiting_checks={k: v for k, v in limits.items() if v["worst_ps"] == 0})

    def failed(fixed):
        return {key: row for key, row in fixed["checks"].items() if row["failures"]}

    result = {key: static[key] for key in (
        "route_sha256", "sta", "probe_sha256", "model", "fixed_schedule", "fixed_read_ps")}
    result.update(corners={}, common_nominal_rc=timing(static["common_nominal_rc"]),
                  common_all_rc=timing(static["common_all_rc"]), words=measured["words"],
                  leaf_thresholds=[0.1, 0.5, 0.9], measurements={})
    for name, corner in static["corners"].items():
        item = {k: v for k, v in corner.items() if k != "rc" and not k.startswith("retimed_")}
        for key in ("retimed_jitter_only", "retimed_rc_only", "retimed_variation_only",
                    "retimed_all_rc"):
            item[key] = timing(corner[key])
        item["rc"] = {}
        for factor, row in corner["rc"].items():
            item["rc"][factor] = dict(
                spef_sha256=row["spef_sha256"], retimed=timing(row["retimed"]),
                fixed_failures=failed(row["fixed"]), stressed_failures=failed(row["fixed_stressed"]))
        result["corners"][name] = item
    for name, report in measured["corners"].items():
        if (report["route_sha256"] != static["route_sha256"] or report["corner"] != name
                or report["read_ps"] != measured["read_ps"] or report["words"] != measured["words"]):
            raise ValueError(f"transient inputs differ at {name}")
        result["measurements"][name] = {
            key: value for key, value in report.items() if key not in ("route_sha256", "words")}
        result["measurements"][name]["leaf_crossings"] = leaf_crossings(out / name, report)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--libdir", type=Path, default=os.environ.get(
        "SKY130HD", route.OPENROAD / "test/sky130hd"))
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--schedule", type=Path)
    source.add_argument("--trial", type=Path, help="saved trial with schedule and trained read")
    parser.add_argument("--read-ps", type=float)
    parser.add_argument("--rc", type=float, nargs="+", default=[0.8, 1, 1.2])
    parser.add_argument("--jitter-ps", type=int, default=10)
    parser.add_argument("--variation", type=float, default=0.05)
    parser.add_argument("--tt-burst", type=Path, help="remeasure a saved fixed-read TT burst")
    parser.add_argument("--transient", choices=LIBRARIES, nargs="+",
                        help="run a fixed dot schedule on these ngspice corners")
    parser.add_argument("--words", type=lambda word: int(word, 0), nargs="+",
                        help="packed 32-bit operands, default first four directed stress words")
    parser.add_argument("--step-ps", type=int, default=5)
    parser.add_argument("--measure-only", action="store_true", help="recheck saved corner transients")
    parser.add_argument("--archive", type=Path, help="write compact static and transient evidence")
    args = parser.parse_args()
    if args.trial:
        if args.read_ps is not None:
            parser.error("--trial supplies the read delay")
        trial = read(args.trial)
        args.read_ps = trial["read_ps"]
        schedule = trial["schedule"]
        if trial["route"]["sha256"] != evidence.inventory(args.variant)[0]["sha256"]:
            raise ValueError("trial belongs to a different route")
    else:
        schedule = read(args.schedule) if args.schedule else None
    if bool(schedule) != (args.read_ps is not None):
        parser.error("supply both --schedule and --read-ps")
    if (args.tt_burst or args.transient) and not schedule:
        parser.error("transients require --schedule and --read-ps")
    if (args.words or args.measure_only or args.archive) and not args.transient:
        parser.error("--words, --archive and --measure-only require --transient")
    if args.transient and len(set(args.transient)) != len(args.transient):
        parser.error("choose each corner once")
    if args.measure_only:
        static = read(args.out / "static.json")
        route_hashes = evidence.inventory(args.variant)[0]["sha256"]
        if (static["route_sha256"] != route_hashes or static["fixed_schedule"] != schedule
                or static["fixed_read_ps"] != args.read_ps):
            raise ValueError("route, schedule or read delay differs from the original run")
    else:
        static = screen(args.variant, args.out, args.libdir, schedule, args.read_ps,
                        rc=args.rc, jitter_ps=args.jitter_ps, variation=args.variation)
    errors = False
    if args.tt_burst:
        saved = saved_tt(args.variant, schedule, args.read_ps, args.tt_burst)
        path = args.out / "saved_tt.json"
        if args.measure_only:
            if saved != read(path):
                raise ValueError("saved TT measurements changed")
        else:
            route.write_json(path, saved)
        errors = saved["report"]["verdict"] != "pass"
    if args.transient:
        result = transients(args.variant, args.out, schedule, args.read_ps, args.transient,
                            args.words, args.step_ps, args.measure_only)
        path = args.out / "transients.json"
        if args.measure_only:
            if result != read(path):
                raise ValueError("transient measurements changed")
        else:
            route.write_json(path, result)
        if args.archive:
            route.write_json(args.archive, compact(static, result, args.out))
        errors |= any(report["verdict"] != "pass" for report in result["corners"].values())
    return int(errors)


if __name__ == "__main__":
    raise SystemExit(main())
