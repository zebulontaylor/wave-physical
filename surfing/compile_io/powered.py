"""Verify a driven clock on a routed registered graph without changing the original trial."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from surfing.compile import emit
from surfing.extracted import network
from surfing.readout import registered as reg
from surfing.root_drive import corners, drive
from . import bench, check, clocking, interface


def load(route, corner):
    """Report the characterized external pin loads plus extracted interconnect, in fF."""
    g = reg.read(route / "graph.json")
    rc = reg.read(route / "rc.json")
    pins = reg.read(Path(clocking.__file__).with_name("clock_limits.json"))[corner]["pin_ff"]
    result = {}
    for net, role in g["ports"].items():
        if role != "input":
            continue
        cap = 0
        custom = []
        for pin, direction in g["nets"][net].items():
            if direction == "output":
                continue
            name, port = pin.split(":")
            kind = g["cells"][name][0]
            if kind not in pins:
                custom.append(pin)
            else:
                if port != clocking.PINS[kind]:
                    raise ValueError(f"uncharacterized load {pin}")
                cap += pins[kind]
        result[net] = dict(
            rc[net],
            sinks=len(g["nets"][net]) - 1,
            hd_ff=round(cap, 5),
            known_ff=round(rc[net]["cap_ff"] + cap, 5),
            custom=custom,
        )
    return result


def fanout(d, route):
    """Keep the extracted root and buffer outputs, and measure the actual clear load."""
    graph = reg.read(route / "graph.json")
    names = network.pin_names(graph)
    pin_ff = reg.read(Path(clocking.__file__).with_name("clock_limits.json"))[d["corner"]]["pin_ff"]
    deck = d["deck"]
    devices = {line.split()[0].lower(): line for line in deck.splitlines() if line.startswith("X")}
    source = dict(d["source"], words=[0] * 3)
    lines = deck.split("Vclk ", 1)[0].splitlines()
    source_lines = bench.stimulus(dict(d, source=source), d["high_ps"])
    lines.extend(source_lines[2:6])
    lines.extend(
        [
            f"Vclear reset_source 0 PWL(0 {d['supply_v']} 100p {d['supply_v']} 130p 0)",
            "Vreset reset_source clear 0",
            "Hreset clear_amps 0 Vreset 1",
        ]
    )
    nets = {"clk", "clear"}
    for pin, direction in sorted(graph["nets"]["clk"].items()):
        if direction != "input":
            continue
        name = pin.split(":")[0]
        lines.append(devices[name])
        net = graph["cells"][name][1]["X"]
        nets.add(net)
        for sink, role in sorted(graph["nets"][net].items()):
            if role == "input":
                kind = graph["cells"][sink.split(":")[0]][0]
                lines.append(f"Cload{len(lines)} {names[sink]} 0 {pin_ff[kind]}f")
    reset = []
    for pin, role in sorted(graph["nets"]["clear"].items()):
        if role == "input":
            name = pin.split(":")[0]
            tokens = devices[name].split()
            if tokens[-1] != "surf_rx" or tokens[3] != names[pin]:
                raise ValueError(f"unknown clear load {pin}")
            tokens[1:3] = ["0", "0"]
            lines.extend([" ".join(tokens), f"Cstatic{len(reset)} {tokens[4]} 0 2f"])
            reset.append(names[pin])
    wires = [x for x in deck.splitlines() if x.startswith(("Rrc", "Crc"))]
    lines.extend(drive.selected_wires(graph, names, wires, nets))
    watch = sorted(nets) + reset + d["annotation"]["clock"]["pin_names"]
    for j in range(0, len(watch), 24):
        lines.append(".save " + " ".join(f"v({x})" for x in watch[j : j + 24]))
    stop = (
        reg.replay.roots(dict(source=source))[-1] + d["high_ps"] + max(1200, emit.PERIOD_PS[d["corner"]])
    )
    step = 2 if d["corner"] != "ss" else 5
    lines.extend(
        [
            ".save i(vdd) v(clear_amps)",
            ".control",
            "set num_threads=1",
            ".endc",
            f".tran {step}p {stop}p 0 {step}p",
            ".end",
            "",
        ]
    )
    return dict(
        d,
        deck="\n".join(lines),
        source=dict(source, stop_ps=stop),
        step_ps=step,
        reset_pins=reset,
        fanout_nets=sorted(nets - {"clk", "clear"}),
    )


def driven(d, insertion=0, feed_ff=4):
    if d["annotation"]["mode"] != "extracted":
        raise ValueError("need a routed registered circuit")
    powered = drive.attach(d, 1, insertion, feed_ff)
    kinds = dict(d["physical_kinds"])
    kinds.update(xpre=interface.HD + "clkinv_2", xdriver0=interface.HD + "bufinv_16")
    return dict(
        powered,
        physical_kinds=kinds,
        clock_paths=dict(
            d["clock_paths"], root=[dict(r, net="port_clk") for r in d["clock_paths"]["root"]]
        ),
    )


def measurement(d, work):
    t, s = drive.samples(d, work)
    inputs = {k: v for k, v in d.items() if k not in ("capture_clocks", "selected")}
    result = drive.measure(inputs, t, s, **corners.electrical(d["corner"]))
    result["edges"] = {
        name: reg.trace.edges(t, s[name], d["supply_v"] / 2)
        for name in ["clk", "port_clk", *d["annotation"]["clock"]["pin_names"]]
    }
    if "reset_pins" not in d:
        # Reproduce the pairing attempted by a direct-port checker on this
        # exact waveform. This diagnostic never selects the actual budget.
        result["generator_pairing"] = check.input_check(
            dict(d, insertion_ps=0), t, s, reg.replay.roots(d)
        )
    if "reset_pins" in d:
        # At 400 ps the reset driver and its distributed capacitance have settled.
        a = s["clear_amps"]
        charge = -sum((y - x) * (i + j) / 2 for x, y, i, j in zip(t, t[1:], a, a[1:]) if y <= 400)
        reset = [reg.trace.edges(t, s[p], d["supply_v"] / 2)["fall_ps"] for p in d["reset_pins"]]
        if not all(len(edges) == 1 for edges in reset):
            raise ValueError("clear did not reach every receiver once")
        result["reset"] = dict(
            estimated_ff=round(1000 * charge / d["supply_v"], 3), fall_ps=reg.span([e[0] for e in reset])
        )
        result["clocks"]["first_stage"] = drive.clocks(d, t, s, d["fanout_nets"])
    return result


def timing_guard(source, driver, high, insertion, step):
    """Require one complete pulse in every declared port interval.

    Allow two solver steps of total edge error relative to the fixed budget.
    Each actual clocked path also has its own slew and setup/hold checks.
    """
    roots = reg.replay.roots(dict(source=source))
    edges = driver["edges"]
    period = source["period_ps"]
    errors = {}
    if (
        edges["clk"]["rise_ps"] != roots
        or len(edges["clk"]["fall_ps"]) != len(roots)
        or reg.trace.widths(edges["clk"]) != [source["high_ps"]] * len(roots)
    ):
        errors["source"] = "different input pulses"
    for pin, row in edges.items():
        if [b for _, b in reg.transitions(row)] != [1, 0] * len(roots):
            errors[pin] = "missing or extra edge"
        elif any(
            not root <= rise < fall < root + period
            for root, rise, fall in zip(roots, row["rise_ps"], row["fall_ps"], strict=True)
        ):
            errors[pin] = "pulse crosses generator interval"
    delta = {}
    for key, offset in (("rise_ps", insertion), ("fall_ps", insertion + high)):
        times = edges["port_clk"][key]
        if len(times) == len(roots):
            delta[key] = reg.span([t - r - offset for t, r in zip(times, roots, strict=True)])
            if max(abs(x) for x in delta[key]) > 2 * step:
                errors[key] = "outside fixed port budget"
    return dict(passed=not errors, errors=errors, delta_ps=delta, limit_ps=2 * step)


def budget(result, high):
    """Round the loaded port delay and high-width correction to integer ps."""
    p = result["clocks"]["port"]
    if not result["passed"] or not p["delay_ps"] or not p["high_ps"]:
        raise ValueError("cannot budget a failed clock probe")
    return dict(
        insertion_ps=round(sum(p["delay_ps"]) / 2),
        source_high_ps=round(2 * high - sum(p["high_ps"]) / 2),
    )


def integrated(d, insertion_ps, source_high_ps, *, feed_ff=4, keep_inputs=False):
    """Add the source to a registered transient, with no per-bit or per-edge changes."""
    src = d["source"]
    period = src["period_ps"]
    if not 0 < insertion_ps < period or not 80 < source_high_ps < period - 80:
        raise ValueError("invalid driver insertion or duty")
    drive_high = d["high_ps"]
    if not -period < d["data_offset_ps"] < 0:
        raise ValueError("need a phase relative to the undriven block port")
    # The data delay from the controller can stay fixed in generator time.
    # Otherwise translate the original interface by one insertion allowance.
    offset = d["data_offset_ps"] + (0 if keep_inputs else insertion_ps)
    fixed = dict(
        d,
        source=dict(src, high_ps=source_high_ps, stop_ps=src["stop_ps"] + insertion_ps),
        data_offset_ps=offset,
        high_ps=source_high_ps,
        read_delay_ps=d["read_delay_ps"] + insertion_ps,
    )
    original = "\n".join(bench.stimulus(d, drive_high))
    adjusted = "\n".join(bench.stimulus(fixed, source_high_ps))
    if d["deck"].count(original) != 1:
        raise ValueError("different direct sources")
    step = d["step_ps"]
    deck = d["deck"].replace(original, adjusted)
    direct = f".tran {step}p {src['stop_ps']}p 0 {step}p"
    if deck.count(direct) != 1:
        raise ValueError("different transient stop")
    fixed["deck"] = deck.replace(direct, f".tran {step}p {fixed['source']['stop_ps']}p 0 {step}p")
    return driven(fixed, insertion_ps, feed_ff)


def report(base, d, route, work):
    result = measurement(d, work)
    controls = load(route, d["corner"])
    if result["hardware"]["output_load_ff"] != round(controls["clk"]["known_ff"] + d["feed_ff"], 5):
        raise ValueError("inconsistent driver load")
    row = dict(
        mode="screen" if "reset_pins" in d else "connected",
        corner=d["corner"],
        graph_sha256=emit.metadata(base)["graph_sha256"],
        annotation=d["annotation"],
        source=d["source"],
        direct_high_ps=base["high_ps"],
        source_high_ps=d["high_ps"],
        insertion_ps=d["insertion_ps"],
        controls=controls,
        driver=result,
        step_ps=d["step_ps"],
        energy_per_clock_pj=round(result["energy_pj"] / len(d["source"]["words"]), 6),
        direct_deck_sha256=sha256(base["deck"].encode()).hexdigest(),
        deck_sha256=sha256(d["deck"].encode()).hexdigest(),
        samples_sha256=reg.trace.payload_sha256(work / "trace.raw"),
        includes_sha256={
            p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(work.glob("*.spice"))
        },
        passed=result["passed"],
    )
    if row["mode"] == "screen" and not d["insertion_ps"] and result["passed"]:
        row["proposed"] = budget(result, base["high_ps"])
    if d["insertion_ps"]:
        guard = timing_guard(d["source"], result, base["high_ps"], d["insertion_ps"], d["step_ps"])
        row.update(port_guard=guard, passed=result["passed"] and guard["passed"])
    if row["mode"] == "connected":
        actual = check.measure(d, work)
        row.update(
            registered=actual,
            direct_phase_ps=base["data_offset_ps"],
            direct_read_delay_ps=base["read_delay_ps"],
            passed=actual["passed"] and row["passed"],
        )
    return row


def from_run(folder):
    """Recover a passing routed training setting, rejecting changes to its physical deck."""
    run = reg.read(folder / "run.json")
    stages = run["stages"]
    root = folder / "registered"
    schedule = reg.read(root / "schedule.json")
    lock = reg.read(root / "frozen.json")
    if (
        run["status"] != "pass"
        or run["completed"] not in ("train", "holdout")
        or not schedule["passed"]
        or lock["training"] != schedule["trials"][-1]
        or lock["schedule"] != schedule["selected"]
        or lock["annotation"]["mode"] != "extracted"
    ):
        raise ValueError("need a passing routed registered run")
    graph = Path(stages["graph"]["graph"])
    route = Path(stages["route"]["folder"])
    trial = lock["training"]
    if trial["path"] != f"trial-{len(schedule['trials']) - 1}":
        raise ValueError("different accepted trial")
    saved = root / trial["path"] / "results.json"
    for file, expected in (
        (root / "schedule.json", stages["registered"]["schedule_sha256"]),
        (root / "frozen.json", schedule["frozen_sha256"]),
        (saved, trial["results_sha256"]),
        (graph, stages["graph"]["file_sha256"]),
        (folder / "training.hex", stages["vectors"]["vectors_sha256"]),
        (route / "routed.spef", run["spef_sha256"]),
    ):
        if sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError(f"changed registered input {file.name}")
    r = reg.read(saved)
    d = bench.design(
        reg.read(graph),
        emit.vectors(folder / "training.hex"),
        lock["corner"],
        route=route,
        period=trial["period_ps"],
        capture=trial["cycles"],
        read_ps=trial["read_delay_ps"],
        phase_ps=trial.get("phase_ps"),
        folded=r["profile"] != "tight",
        weak=r["profile"] == "weak",
    )
    if (
        d["annotation"] != lock["annotation"]
        or sha256(d["deck"].encode()).hexdigest() != trial["deck_sha256"]
        or emit.metadata(d)["graph_sha256"] != run["graph_sha256"]
    ):
        raise ValueError("training deck differs from saved trial")
    return d, route


def use_screen(d, screen, feed):
    if (
        screen["mode"] != "screen"
        or not screen["passed"]
        or not screen["driver"]["passed"]
        or screen["graph_sha256"] != emit.metadata(d)["graph_sha256"]
        or screen["annotation"] != d["annotation"]
        or screen["corner"] != d["corner"]
        or screen["source"]["period_ps"] != d["source"]["period_ps"]
        or screen["source_high_ps"] != d["high_ps"]
        or screen["direct_high_ps"] != d["high_ps"]
        or screen["driver"]["hardware"]["feeder_ff"] != feed
        or screen["proposed"] != budget(screen["driver"], d["high_ps"])
    ):
        raise ValueError("different fanout probe, source setting or extracted route")
    return screen["proposed"]


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path, nargs="?")
    p.add_argument("vectors", type=Path, nargs="?")
    p.add_argument("--route", type=Path)
    p.add_argument(
        "--run", type=Path, help="recover the selected setup from a routed registered lab run"
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--period", type=int)
    p.add_argument("--high-ps", type=int, help="target high width at the routed block port")
    p.add_argument("--phase-ps", type=int, help="original direct input offset")
    p.add_argument("--capture", type=int)
    p.add_argument("--drain", type=int)
    p.add_argument("--read-after-capture", type=int)
    p.add_argument("--corner", choices=emit.PERIOD_PS)
    emit.profile_options(p)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--screen", action="store_true", help="three-clock fanout and reset probe")
    mode.add_argument("--apply-screen", type=Path, help="use a prior probe's fixed timing budget")
    mode.add_argument("--insertion-ps", type=int, help="explicit fixed insertion for a connected run")
    p.add_argument("--source-high-ps", type=int, help="explicit generator high width")
    p.add_argument(
        "--feed-ff", type=int, default=4, help="additional unplaced driver feeder capacitance"
    )
    p.add_argument(
        "--keep-inputs", action="store_true", help="keep data edges fixed relative to the generator"
    )
    p.add_argument(
        "--fanout-only", action="store_true", help="test a fixed budget on the loaded root alone"
    )
    replay = p.add_mutually_exclusive_group()
    replay.add_argument("--measure-only", action="store_true")
    replay.add_argument("--stage", action="store_true")
    a = p.parse_args()
    if a.run:
        if (
            any(
                x is not None
                for x in (
                    a.graph,
                    a.vectors,
                    a.route,
                    a.period,
                    a.high_ps,
                    a.phase_ps,
                    a.capture,
                    a.drain,
                    a.read_after_capture,
                    a.corner,
                )
            )
            or a.tight
            or a.weak
        ):
            p.error("--run determines the complete direct trial")
        base, route = from_run(a.run)
    else:
        if not (a.graph and a.vectors and a.route):
            p.error("provide a graph, vectors and --route or use --run")
        route = a.route
        base = bench.design(
            reg.read(a.graph),
            emit.vectors(a.vectors),
            a.corner or "tt",
            route=route,
            period=a.period,
            high_ps=a.high_ps,
            phase_ps=a.phase_ps,
            capture=2 if a.capture is None else a.capture,
            drain=a.drain,
            read_ps=a.read_after_capture,
            weak=a.weak,
            folded=not a.tight,
        )
    if a.screen:
        if a.keep_inputs or a.fanout_only or a.source_high_ps is not None:
            p.error("use --high-ps for a fanout probe")
        d = driven(fanout(base, route), feed_ff=a.feed_ff)
    else:
        if a.apply_screen:
            if a.source_high_ps is not None:
                p.error("--apply-screen fixes the generator high time")
            params = use_screen(base, reg.read(a.apply_screen), a.feed_ff)
        else:
            if a.source_high_ps is None:
                p.error("explicit insertion needs --source-high-ps")
            params = dict(insertion_ps=a.insertion_ps, source_high_ps=a.source_high_ps)
        if a.fanout_only:
            if a.keep_inputs:
                p.error("the fanout probe has no data sources")
            h = params["source_high_ps"]
            period = base["source"]["period_ps"]
            if not 80 < h < period - 80 or not 0 < params["insertion_ps"] < period:
                p.error("invalid fanout duty or insertion")
            screen = dict(base, source=dict(base["source"], high_ps=h), high_ps=h)
            d = driven(fanout(screen, route), params["insertion_ps"], a.feed_ff)
        else:
            d = integrated(base, feed_ff=a.feed_ff, keep_inputs=a.keep_inputs, **params)
    if not a.measure_only:
        bench.stage(d, a.out)
        if a.stage:
            print(a.out / "run.sp")
            return 0
        bench.run.simulate(a.out)
    row = report(base, d, route, a.out)
    path = a.out / "results.json"
    if a.measure_only and path.exists():
        if reg.read(path) != json.loads(json.dumps(row)):
            raise ValueError("measurement differs from existing report")
    else:
        path.write_text(json.dumps(row, sort_keys=True, indent=2, allow_nan=False) + "\n")
    print(
        "PASS" if row["passed"] else "FAIL",
        row["mode"],
        row.get("proposed", row.get("registered", {}).get("errors")),
        path,
    )
    return int(not row["passed"])


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print("ERROR", exc, file=sys.stderr)
        raise SystemExit(2) from exc
