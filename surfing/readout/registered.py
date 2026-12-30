"""Simulate the generated dot and all register paths on the same extracted wires."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc import deck, dot
from surfing.compact_wire import measure as wire
from surfing.compact_wire.run import stimulus
from surfing.extracted import network
from surfing.readout import connected, replay, routed
from surfing.registered_route import run as physical
from surfing.reference import hd
from surfing.reference.measure import band
from surfing.sync.check import slews, transitions
from surfing.tile import trace
from surfing.tile.measure import span
from surfing.wires import build, report

VDD = 1.8


def read(path):
    return json.loads(path.read_bytes())


def source(route):
    """Recover each generated master from the source route and check the added HD logic."""
    g = read(route / "graph.json")
    original = physical.SOURCE.with_name(g["source_trial"])
    options = {key: True for key in ("split", "spares") if g.get(key)}
    base, raw = physical.graph_from(original, **options)
    for key in (
        "ports",
        "cells",
        "nets",
        "branches",
        "physical_kinds",
        "profile",
        "layout_sha256",
        "dense_spice_sha256",
        "narrow_spice_sha256",
        "deck_sha256",
        "source_spef_sha256",
        "source_placement_sha256",
    ):
        if base[key] != g[key]:
            raise ValueError(f"registered route mismatches source {key}")
    if (route / "source.spice").read_text() != raw or replay.digest(raw.encode()) != g["deck_sha256"]:
        raise ValueError("wrong physical netlist")
    d, _ = deck.design(original)
    d = deck.layout(dict(stimulus(d, 6, 640, 70), annotation={}), g["profile"])
    core = {
        line.split()[0].lower(): line
        for line in d["deck"].splitlines()
        if line.startswith(("X", "Cpad"))
    }
    boundary = {
        line.split()[0].lower(): line for line in raw.splitlines() if line.split()[0].lower() not in core
    }
    if set(core) | set(boundary) != g["cells"].keys():
        raise ValueError("missing physical devices")
    return g, d, core | boundary


def terminals(g, devices):
    """Use the model's actual signal pin order and keep distinct SPEF load nodes."""
    names = {k: v.lower() for k, v in network.pin_names(g).items()}
    if len(set(names.values())) != len(names):
        raise ValueError("SPICE aliases short sink pins")
    used = set()
    lines = []
    for label, line in devices.items():
        kind, pins = g["cells"][label]
        physical_kind = g["physical_kinds"][label]
        args = line.split()
        if kind in physical.PINS:
            if args[-1] != kind or physical_kind != physical.HD + kind:
                raise ValueError(f"wrong HD master {label}")
            order = physical.PINS[kind]
            indices = [*range(1, len(order)), len(args) - 2]
        elif label.startswith("cpad"):
            order, indices = ["a"], [1]
        else:
            if args[-1] != physical_kind:
                raise ValueError(f"wrong generated master {label}")
            order = build.PINS["inv" if kind == "tree_inv" else kind].split()
            indices = list(range(1, len(order) + 1))
        for pin, i in zip(order, indices, strict=True):
            port = f"{label}:{pin}"
            original = args[i]
            if kind not in physical.PINS and original == "clk":
                original = f"spine{label[2]}" if g["design"] == "tile_reg" else "spine"
            net = g["branches"].get(original, [original])[0]
            if net != pins[pin] or port not in g["nets"][net]:
                raise ValueError(f"different logical node on {port}")
            args[i] = names[port]
            used.add(port)
        lines.append(" ".join(args))
    if used != names.keys() - g["ports"].keys():
        raise ValueError("incomplete pin coverage")
    return names, lines


def extracted(route, g, names):
    audit = read(route / "results.json")
    for name in ("graph.json", "routed.spef", "cells.lef", "rc.json", "sink_r.json", "source.spice"):
        if audit["sha256"][name] != report.digest(route / name):
            raise ValueError(f"changed {name}")
    spef = (route / "routed.spef").read_text()
    loads, paths = report.extract(spef, g["nets"])
    if loads != read(route / "rc.json") or paths != read(route / "sink_r.json"):
        raise ValueError("different extracted loads or sinks")
    lines, stats = network.wires(g, spef, names, coupled=True)
    clock_pins = [pin for pin, direction in g["nets"]["clk"].items() if direction == "input"]
    if any(g["cells"][pin.split(":")[0]][0] != "clkbuf_4" for pin in clock_pins):
        raise ValueError("unexpected root load")
    stats["clock"] = dict(
        loads["clk"],
        sinks=len(clock_pins),
        pin_names=[names[p] for p in clock_pins],
        total_with_pins_ff=round(loads["clk"]["cap_ff"] + 2.106 * len(clock_pins), 5),
    )
    stats.update(
        connected_pins=len(names) - len(g["ports"]),
        external_ports=len(g["ports"]),
        route=route.name,
        coupled=True,
        spef_sha256=report.digest(route / "routed.spef"),
        graph_sha256=report.digest(route / "graph.json"),
        results_sha256=report.digest(route / "results.json"),
        cell_area_um2=g["cell_area_um2"],
        core_cell_area_um2=g["core_cell_area_um2"],
        boundary_area_um2=g["boundary_area_um2"],
        cells=len(g["cells"]),
        nets=len(g["nets"]),
        hd_cells=Counter(kind for kind, _ in g["cells"].values() if kind in physical.PINS),
    )
    return lines, stats


def stimulus_lines(words, period, high, phase, inputs, outputs):
    roots = [200 + i * period for i in range(len(words))]
    lines = ['.include "hd.spice"', '.include "latch.spice"', "Vclk clk 0 PWL(0 0"]
    for t in roots:
        lines.append(f"+ {t-40}p 0 {t+40}p 1.8 {t+high-40}p 1.8 {t+high+40}p 0")
    lines[-1] += ")"
    lines.append("Vclear clear 0 PWL(0 1.8 100p 1.8 130p 0)")
    lines.extend(routed.launch.drive_word(words, i, roots, phase, 80, VDD) for i in range(inputs))
    lines.extend(f"Cout{i} out{i} 0 6f" for i in range(outputs))
    return lines


def operands(name, stress=False, vectors=None):
    if vectors is not None:
        words = list(vectors)
        width = 64 if name == "tile" else 32
        if stress or not words or any(type(w) is not int or w < 0 or w >= 1 << width for w in words):
            raise ValueError("expected one explicit set of unsigned input vectors")
        return words
    if not stress:
        words = connected.run.analog(name)
        return words + [words[-1]]
    plan = replay.HERE.parents[2] / "wave-eda/surfing/transfer/routed/guide640_extremes_plan.json"
    words = [int(x, 16) for x in read(plan)["words_hex"]]
    if name != "tile" or len(words) != 9 or any(w < 0 or w >= 2**64 for w in words):
        raise ValueError("expected nine 64-bit transfer vectors")
    return words


def circuit(route, period=640, high=303, phase=None, *, stress=False, vectors=None):
    g, d, devices = source(route)
    tile = d["name"] == "tile"
    inputs = 64 if tile else 32
    outputs = len(d["graph"]["outputs"])
    if phase is None:
        phase = -165 if tile else -174
    names, lines = terminals(g, devices)
    wires, stats = extracted(route, g, names)
    src = d["source"]
    words = operands(d["name"], stress, vectors)
    words += [words[-1]] * connected.DRAIN
    stop = src["rise_ps"] + (len(words) - 1) * period + max(2600, 4 * period + 100)
    header = d["deck"].split("Vclk ", 1)[0].splitlines()
    net = header + stimulus_lines(words, period, high, phase, inputs, outputs) + lines + wires
    signals = sorted(set(names.values()))
    for i in range(0, len(signals), 24):
        net.append(".save " + " ".join(f"v({v})" for v in signals[i : i + 24]))
    net.extend(
        [".save i(vdd)", ".control", "set num_threads=1", ".endc", f".tran 5p {stop}p 0 5p", ".end", ""]
    )
    return dict(
        d,
        source=dict(src, words=words, period_ps=period, stop_ps=stop),
        deck="\n".join(net),
        annotation=stats,
        roots=[
            f"pin_xb{k}_{pin}" for k in range(len(d["pins"]["spines"])) for pin in ("0_a", "neg0_in")
        ],
        data_offset_ps=phase,
        stress=stress,
        registered_profile=g["profile"],
        high_ps=high,
        capture_clocks=[f"pin_xout{i}_clk" for i in range(outputs)],
        capture_q=[f"out{i}" for i in range(outputs)],
    )


def simulate(d, dest):
    dot.stage(d, dest)
    hd.stage(dest, "tt")
    (dest / "latch.spice").write_text(routed.launch.latch())
    dot.simulate(dest)


def interface_timing(d, t, s):
    """Use a single block-port time reference for every word, close and capture."""
    period = d["source"]["period_ps"]
    roots = replay.roots(d)
    offset = d["data_offset_ps"]

    def clocks(pins):
        delay, high, low, slew = [], [], [], []
        for pin in pins:
            e = trace.edges(t, s[pin], 0.9)
            delay.extend(a - b for a, b in zip(e["rise_ps"], roots, strict=True))
            high.extend(trace.widths(e))
            low.extend(a - b for a, b in zip(e["rise_ps"][1:], e["fall_ps"][:-1], strict=True))
            slew.extend(slews(t, s[pin], VDD))
        return dict(delay_ps=span(delay), high_ps=span(high), low_ps=span(low), slew_ps=span(slew))

    def input_window(width):
        first, last = [], []
        for i in range(width):
            pin = f"ext{i}"
            for root, word in zip(roots, d["source"]["words"], strict=True):
                value, a, b = band(t, s[pin], root + d.get("insertion_ps", 0), VDD)
                if value != word >> i & 1:
                    raise ValueError(f"wrong stimulus on {pin}")
                first.append(a - root)
                last.append(b - root)
        return [round(max(first), 3), round(min(last), 3)]

    ext = d.get("input_width", 64 if d.get("name") == "tile" else 32)
    return dict(
        period_ps=period,
        port=clocks(["clk"]),
        buffers=clocks(d["annotation"]["clock"]["pin_names"]),
        # The 80 ps linear ramp spends 32 ps between 10% and 50%.
        supplied_input_ps=[offset + 32, period + offset - 32],
        sampled_input_ps=input_window(ext),
        close=clocks([f"pin_xl{i}_gate_n" for i in range(ext)]),
        capture=clocks(d["capture_clocks"]),
    )


def arrival(d, t, s):
    """Check every latch at its actual close, and every transmitter at both edges of its active pulse."""
    words = d["source"]["words"]
    roots = replay.roots(d)
    measurements = {
        name: []
        for name in (
            "low",
            "rise_slew",
            "fall_slew",
            "data_slew",
            "delay",
            "ext_pre",
            "ext_post",
            "tx_pre",
            "tx_post",
            "spine",
            "spine_high",
        )
    }

    def add(key, i, j, value):
        measurements[key].append((value, i, j))

    tile = d.get("name") == "tile"
    width = d.get("input_width", 64 if tile else 32)
    inverted = d.get("invert_inputs", tile)
    if type(width) is not int or width < 1 or type(inverted) is not bool:
        raise ValueError("invalid input width or polarity")
    for i in range(width):
        gate = f"pin_xl{i}_gate_n"
        src = f"pin_xl{i}_d"
        expected = [(w >> i & 1) ^ inverted for w in words]
        changes = sum(a != b for a, b in zip(expected, expected[1:]))
        edge = trace.edges(t, s[gate], 0.9)
        for level in (0.18, 0.9, 1.62):
            pulse = trace.edges(t, s[gate], level)
            if [bit for _, bit in transitions(pulse)] != [1, 0] * len(words):
                raise ValueError(f"runt or missing clock at {gate}")
        slopes = slews(t, s[gate], VDD)
        for key, pairs in (
            ("rise_slew", slopes[: len(words)]),
            ("fall_slew", slopes[len(words) :]),
            ("data_slew", slews(t, s[src], VDD)),
        ):
            for j, value in enumerate(pairs):
                add(key, i, j, value)
        for pin in (src, f"lat{i}", f"d{i}"):
            if len(slews(t, s[pin], VDD)) != changes:
                raise ValueError(f"unexpected transition on {pin}")
        for j, (cl, want, root) in enumerate(zip(edge["rise_ps"], expected, roots, strict=True)):
            ext, a, b = band(t, s[src], cl, VDD)
            if ext != want:
                raise ValueError(f"incorrect input at latch {i}")
            if j:
                add("low", i, j, cl - edge["fall_ps"][j - 1])
            add("delay", i, j, cl - root)
            add("ext_pre", i, j, cl - a)
            add("ext_post", i, j, b - cl)
    mapping = d.get("tx_bits", range(len(d["groups"])))
    if len(mapping) != len(d["groups"]) or set(mapping) != set(range(width)):
        raise ValueError("incomplete transmitter mapping")
    for i, bit in enumerate(mapping):
        expected = [w >> bit & 1 for w in words]
        if len(slews(t, s[f"pin_xtx{i}_d"], VDD)) != sum(a != b for a, b in zip(expected, expected[1:])):
            raise ValueError(f"extra or missing TX{i} data transition")
        fast = trace.edges(t, s[f"f{d['groups'][i][0]}"], 0.18)
        for j, (want, a, b) in enumerate(zip(expected, fast["rise_ps"], fast["fall_ps"], strict=True)):
            v, left, right = band(t, s[f"pin_xtx{i}_d"], (a + b) / 2, VDD)
            if v != want:
                raise ValueError(f"incorrect D on TX {i}, launch {j}")
            add("tx_pre", i, j, a - left)
            add("tx_post", i, j, right - b)
    for i, pin in enumerate(d["roots"]):
        pulses = trace.edges(t, s[pin], 0.9)
        for j, (rise, root, high) in enumerate(
            zip(pulses["rise_ps"], roots, trace.widths(pulses), strict=True)
        ):
            add("spine", i, j, rise - root)
            add("spine_high", i, j, high)
    if not all(measurements.values()):
        raise ValueError("missing launch measurements or no changing input")
    value = {key: span([x for x, _, _ in values]) for key, values in measurements.items()}
    witness = {key: [list(min(rows)[1:]), list(max(rows)[1:])] for key, rows in measurements.items()}
    return value, witness


def readout(d):
    """Observe each Q wire at the local flop D pin, each registered word at the block ports."""
    bits = range(len(d["capture_q"]))
    pins = dict(
        d["pins"],
        q=[f"pin_xout{i}_d" for i in bits],
        outputs=[[f"pin_xrx{i}_one", f"pin_xrx{i}_zero"] for i in bits],
    )
    # Fix one read for all words before simulation. The loaded folded leaves
    # use a later read to allow the additional clock and port settling time.
    offset = 220 if d.get("registered_profile") == "folded" else 160
    return dict(d, pins=pins, read_delay_ps=d["source"]["period_ps"] + offset + d.get("insertion_ps", 0))


def capture_failure(output):
    if not output["passed"]:
        return "negative capture margin"
    start, end = output["common_ps"]
    if not start + 20 <= output["read_ps"] <= end - 20:
        return "missing 20 ps registered read guard"
    return None


def bank(d, events):
    from surfing.readout import liberty

    def limits(pins):
        return span([s for pin in pins for s in events["slew_ps"][pin]])

    budget = liberty.capture(limits(d["pins"]["q"]), limits(d["capture_clocks"]))
    return connected.read_bank(dict(d, capture_budget=budget), events, bits=len(d["capture_q"]))


def diagnostics(d, events):
    """Report clock delays and D windows even when common output readout fails."""
    roots = replay.roots(d)
    rows = []
    for bit, (pin, clock) in enumerate(zip(d["pins"]["q"], d["capture_clocks"], strict=True)):
        marks = events["half"][clock]
        edges = marks["rise_ps"]
        rows.append(
            dict(
                bit=bit,
                delay_ps=span([e - r for e, r in zip(edges, roots, strict=True)]),
                high_ps=span(trace.widths(marks)),
                slew_ps=span(events["slew_ps"][clock]),
                setup_ps=round(
                    min(e - a for e, (_, a, b) in zip(edges, events["windows"][pin], strict=True)), 3
                ),
                hold_ps=round(
                    min(b - e for e, (_, a, b) in zip(edges, events["windows"][pin], strict=True)), 3
                ),
            )
        )
    return rows


def failed_output(d, time, signals):
    """Count wrong and unsettled output bits even when a timing check fails first."""
    from surfing.extracted.check import reads

    src = d["source"]
    words = src["words"][: -connected.DRAIN]
    roots = replay.roots(d)[: -connected.DRAIN]
    result = [connected.run.graph.reference(d["name"], w) for w in words]
    delay = connected.DRAIN * src["period_ps"] + d["read_delay_ps"]
    pins = d["capture_q"]
    samples = reads(time, signals, pins, [r + delay for r in roots], result, VDD)
    common = wire.common_reads(time, signals, pins, result, roots, VDD)
    return dict(
        read_ps=delay,
        bad_bits=sum(row["bad_bits"] for row in samples),
        samples=samples,
        common_ps=[span(ab) for ab in common],
    )


def collect(d, dest):
    from surfing.readout import liberty

    if re.search("warning|error|abort", (dest / "run.log").read_text(), re.I):
        raise ValueError("ngspice diagnostics in run.log")
    base = dot.measure(d, dest)
    fields = (
        "annotation",
        "source",
        "step_ps",
        "corner",
        "supply_v",
        "temperature_c",
        "ngspice",
        "deck_sha256",
        "includes_sha256",
        "samples",
        "samples_sha256",
        "energy_pj",
        "quality",
        "coverage",
        "common_q_bands_ps",
        "data_extrema",
        "handoffs",
        "half_supply",
        "timing",
    )
    result = {k: base[k] for k in fields}
    result.update(data_offset_ps=d["data_offset_ps"], high_ps=d["high_ps"], ramp_ps=80)
    if d.get("stress"):
        result["stress"] = True
    if "insertion_ps" in d:
        result["insertion_ps"] = d["insertion_ps"]
    t, s = trace.read_raw(dest / "trace.raw", d["source"]["stop_ps"])
    result["interface"] = interface_timing(d, t, s)
    result["interface"]["output_load_ff"] = 6
    if "shared_inputs" in base:
        result["shared_inputs"] = base["shared_inputs"]
    timing = routed.quiet_tail(d, t, s)
    result["tail"] = timing
    # Each SR output drives a separately timed DFF. Check D at its own edge,
    # then require all registered outputs together.
    errors = result["errors"] = {
        key: value for key, value in base["errors"].items() if key not in ("q", "launch")
    }
    if errors:
        result["first"] = {k: v for k, v in base["audit_at_2t"]["first"].items() if k != "q"}
    if timing["quiet_ps"] <= 0:
        errors["tail"] = "no quiet time"
    try:
        offset = 200 + d.get("insertion_ps", 0)
        origins = [r + offset for r in replay.roots(d)]
        tx = wire.launch(d, t, s, origins)
        result["tx"] = tx
        if tx["launch_10pct_delay_ps"]:
            tx["launch_10pct_delay_ps"] = [round(x + offset, 3) for x in tx["launch_10pct_delay_ps"]]
        if tx["failures"]:
            errors["tx"] = len(tx["failures"])
        value, witness = arrival(d, t, s)
        result["input"] = value
        result["input_witness"] = witness
        result["launch"] = liberty.launch(value)
        if not result["launch"]["passed"]:
            errors["launch"] = "negative input margin"
    except ValueError as exc:
        errors["launch"] = str(exc)
    rd = readout(d)
    try:
        events = connected.observations(rd, t, s)
        payload = (json.dumps(events, separators=(",", ":"), allow_nan=False) + "\n").encode()
        (dest / "pins.json").write_bytes(payload)
        result["events_sha256"] = replay.digest(payload)
        result["clock"] = diagnostics(rd, events)
        result["output"] = bank(rd, events)
        if failure := capture_failure(result["output"]):
            errors["capture"] = failure
    except ValueError as exc:
        errors["capture"] = str(exc)
        result["port_reads"] = failed_output(rd, t, s)
    result["passed"] = not errors
    (dest / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def libraries(route):
    """Match the generated logic models to the exact LEF in the archived route."""
    files = read(replay.HERE / "tight.json")["includes_sha256"]
    del files["tight.spice"]
    for profile in ("tight", "folded"):
        source = deck.SURF / deck.model_folder(profile)
        if deck.digest(source / f"{profile}.lef") == route["layout_sha256"]:
            name = f"{profile}.spice"
            files[name] = replay.digest(deck.shared((source / name).read_text()).encode())
            return files
    raise ValueError("unknown logic footprint")


def validate(row, payload, *, vectors=None):
    """Rebuild the capture check from local pin measurements and the published route."""
    from surfing.readout import liberty

    meta = row["annotation"]
    name = meta["route"]
    reference = read(replay.HERE.parent / "registered_route" / (name + ".json"))
    route = reference["route"]
    cells = route["counts"]
    hd_cells = {n.removeprefix(physical.HD): k for n, k in cells.items() if n.startswith(physical.HD)}
    ports = reference["layout"]["ports"]
    nets = route["routed_nets"] + route["unloaded_nets"]
    if (
        not route["routed"]
        or route["router_violations"]
        or not meta["coupled"]
        or meta["spef_sha256"] != route["sha256"]["routed.spef"]
        or meta["graph_sha256"] != route["sha256"]["graph.json"]
        or meta["results_sha256"] != replay.digest((json.dumps(route, indent=2) + "\n").encode())
        or meta["cell_area_um2"] != route["cell_area_um2"]
        or meta["boundary_area_um2"] != reference["boundary_area_um2"]
        or meta["core_cell_area_um2"] != reference["core_cell_area_um2"]
        or meta["nets"] != nets
        or meta["cells"] != route["physical_cells"]
        or meta["external_ports"] != ports
        or meta["connected_pins"] != nets + route["sink_pins"] - ports
        or meta["hd_cells"] != hd_cells
    ):
        raise ValueError("different physical route")
    clk = meta["clock"]
    _, load, coupling, sinks = reference["interface"]["nets"]["clk"]
    pins = ["pin_" + n.lower().replace(":", "_") for n in sinks]
    if (
        clk["sinks"] != len(pins)
        or clk["pin_names"] != pins
        or clk["cap_ff"] != load
        or clk["coupling_ff"] != coupling
        or clk["max_res_ohm"] != max(sinks.values())
        or clk["total_with_pins_ff"] != round(load + len(pins) * 2.106, 5)
    ):
        raise ValueError("different primary clock load")
    bits = hd_cells["dfxtp_1"]
    design = "tile" if bits == 40 else "dot4"
    words = operands(design, row.get("stress", False), vectors)
    words += [words[-1]] * connected.DRAIN
    period = row["source"]["period_ps"]
    high = row["high_ps"]
    src = dict(
        period_ps=period,
        rise_ps=200,
        words=words,
        stop_ps=200 + (len(words) - 1) * period + max(2600, 4 * period + 100),
    )
    if (
        bits not in (10, 40)
        or row["source"] != src
        or row["events_sha256"] != replay.digest(payload)
        or row["corner"] != "tt"
        or row["supply_v"] != 1.8
        or row["temperature_c"] != 25
        or row["step_ps"] != 5
        or row["ramp_ps"] != 80
        or row["includes_sha256"] != libraries(route)
    ):
        raise ValueError("wrong registered bench")
    iface = row["interface"]
    offset = row["data_offset_ps"]
    observed = iface["sampled_input_ps"]
    if (
        iface["output_load_ff"] != 6
        or iface["period_ps"] != period
        or iface["port"]
        != dict(delay_ps=[0, 0], high_ps=[high, high], low_ps=[period - high] * 2, slew_ps=[48, 48])
        or iface["close"]["delay_ps"] != row["input"]["delay"]
        or iface["supplied_input_ps"] != [offset + 32, period + offset - 32]
        or not all(
            0 <= dt <= 5 for dt in (observed[0] - offset - 32, period + offset - 32 - observed[1])
        )
    ):
        raise ValueError("wrong port timing")
    if liberty.launch(row["input"]) != row["launch"]:
        raise ValueError("wrong input margins")
    rd = readout(
        dict(
            name=design,
            pins={},
            source=src,
            high_ps=high,
            insertion_ps=row.get("insertion_ps", 0),
            registered_profile="folded" if "folded.spice" in row["includes_sha256"] else "tight",
            capture_q=[f"out{i}" for i in range(bits)],
            capture_clocks=[f"pin_xout{i}_clk" for i in range(bits)],
        )
    )
    events = json.loads(payload)
    if diagnostics(rd, events) != row["clock"] or bank(rd, events) != row["output"]:
        raise ValueError("different output data or timing")
    if row["tail"]["quiet_ps"] <= 0 or row["tx"]["failures"] or row["timing"]["failures"]:
        raise ValueError("incorrect pulse delivery")
    errors = {}
    if not row["launch"]["passed"]:
        errors["launch"] = "negative input margin"
    if failure := capture_failure(row["output"]):
        errors["capture"] = failure
    # An otherwise-correct word can hide an incomplete dual-rail reset.
    # Preserve the original failing pair count and require matching evidence
    # at both the first reported pair and the worst trough in that family.
    recovery = {"gates": "data", "logic_inputs": "sink"}
    for key, family in recovery.items():
        if row["quality"][key]["max_reset"]["volts"] < 0.18:
            continue
        issue = family + "_overlap"
        count = row["errors"].get(issue, 0)
        if not 0 < count <= row["quality"][key]["groups"] or row["first"][family]["reason"] != "overlap":
            raise ValueError("missing reset failure")
        errors[issue] = count
    if row["errors"] != errors or row["passed"] != (not errors):
        raise ValueError("wrong verdict")
    if (
        row["half_supply"]["ordered_driver_pulses"] != len(words) * row["coverage"]["drivers"]
        or len(row["handoffs"]) != len(words) - 1
        or row["tx"]["transmitters"] != cells["surf_tx2"]
        or row["coverage"]["receivers"] != bits
    ):
        raise ValueError("incomplete arithmetic coverage")
    for family, metrics in row["quality"].items():
        count = len(words) * metrics["groups"]
        if (
            metrics["expected_rises"] != count
            or metrics["observed_rises"] != count
            or metrics["incomplete_groups"]
            or metrics["min_peak"]["volts"] < 1.62
            or (metrics["max_reset"]["volts"] >= 0.18 and family not in recovery)
        ):
            raise ValueError("wrong pulse count, peak or reset")
    return row


def verify(stem, *, vectors=None):
    path = replay.HERE / stem
    return validate(
        read(path.with_suffix(".json")),
        path.with_name(stem + "-pins.json").read_bytes(),
        vectors=vectors,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--period", type=int, default=640)
    parser.add_argument("--high", type=int, default=303)
    parser.add_argument("--phase", type=int)
    parser.add_argument("--stress", action="store_true", help="use the nine transfer vectors")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    design = circuit(args.route, args.period, args.high, args.phase, stress=args.stress)
    print(design["annotation"], flush=True)
    if args.simulate:
        simulate(design, args.work)
    result = collect(design, args.work)
    print(result.get("launch"), result.get("output", {}).get("margin_ps"), result["errors"])
    raise SystemExit(int(not result["passed"]))
