"""Generate an HD interface and a connected transient for a lowered graph."""

import json
from pathlib import Path
import re

from surfing.compact import launch
from surfing.compile import emit
from surfing.extracted import run
from surfing.readout import registered
from surfing.reference import hd
from surfing.wires import build
from surfing.wires.report import digest
from . import clocking, interface


def default_phase(corner, period):
    """Give the slower SS input latches more setup time before the root crossing."""
    return -(period // (3 if corner == "ss" else 5))


def stimulus(d, high):
    """One ideal 80 ps clock source and one common external data phase."""
    vdd = d["supply_v"]
    words = d["source"]["words"]
    roots = registered.replay.roots(d)
    lines = ['.include "hd.spice"', '.include "latch.spice"', "Vclk clk 0 PWL(0 0"]
    for t in roots:
        lines.append(f"+ {t - 40}p 0 {t + 40}p {vdd} {t + high - 40}p {vdd} {t + high + 40}p 0")
    lines[-1] += ")"
    lines.append(f"Vclear clear 0 PWL(0 {vdd} 100p {vdd} 130p 0)")
    for i in range(emit.launch_ids(d["graph"])[-1] + 1):
        lines.append(launch.drive_word(words, i, roots, d["data_offset_ps"], 80, vdd))
    lines.extend(f"Cout{i} out{i} 0 6f" for i in range(len(d["graph"]["outputs"])))
    return lines


def estimates(d, graph, names):
    """Retain compiled core RC and replace the SR port loads with wired DFFs."""
    wires = [
        line
        for line in d["deck"].splitlines()
        if line.startswith(("R", "C")) and not re.match(r"Cq\d+ ", line)
    ]
    idx = 0
    for net, pins in sorted(graph["nets"].items()):
        (driver,) = [pin for pin, role in pins.items() if role == "output"]
        first = names[driver]
        for pin, role in sorted(pins.items()):
            last = names[pin]
            # The timing tree already has distributed pi sections.
            if role != "input" or last in graph["branches"]:
                continue
            wires.append(f"Rrc{idx} {first} {last} 20")
            if any(
                graph["physical_kinds"].get(p.split(":")[0], "").startswith(interface.HD)
                for p in (driver, pin)
            ):
                wires.extend((f"Crc{idx}a {first} 0 1f", f"Crc{idx}b {last} 0 1f"))
            idx += 1
    loads = sorted(names[pin] for pin, role in graph["nets"]["clk"].items() if role == "input")
    return wires, dict(
        ideal=False,
        mode="estimated",
        coupled=False,
        clock=dict(sinks=len(loads), cap_ff=2 * len(loads), pin_names=loads),
    )


def extracted(route, graph, names, devices):
    """Only a newly routed registered design can supply extracted I/O loads."""
    routed = json.loads((route / "graph.json").read_text())
    for key in (
        "design",
        "topology",
        "profile",
        "ports",
        "cells",
        "physical_kinds",
        "branches",
        "nets",
        "spines",
        "depth",
        "counts",
        "cell_area_um2",
        "boundary_area_um2",
        "core_cell_area_um2",
        "deck_sha256",
    ):
        if graph[key] != routed.get(key):
            raise ValueError(f"different registered circuit on {key}")
    text = "\n".join(devices.values()) + "\n"
    if (route / "source.spice").read_text() != text:
        raise ValueError("different generated devices")
    audit = json.loads((route / "results.json").read_text())
    if not audit["routed"] or audit["router_violations"]:
        raise ValueError("incomplete or invalid registered route")
    # Check the generated geometry itself. A proxy of the same width
    # changes the SPEF pin endpoints even when all instance names match.
    lef = (route / "cells.lef").read_text()
    custom = {kind for kind in graph["counts"] if not kind.startswith(interface.HD)}
    logic = emit.library(graph["profile"], custom & emit.ARITY.keys())
    controls = emit.library("narrow", custom - emit.ARITY.keys())
    hashes = {p.stem: digest(p.with_suffix(".spice")) for p in (logic, controls)}
    emit.check_profiles(routed, graph["profile"], hashes)
    arithmetic, support = logic.read_text(), controls.read_text()
    for master in graph["counts"]:
        macro = build.macro_text(lef, master)
        if master.startswith(interface.HD):
            width, height = map(float, re.search(r"SIZE\s+(\S+)\s+BY\s+(\S+)", macro).groups())
            if height != 2.72 or abs(width - graph["widths"][master] * build.PITCH) > 1e-6:
                raise ValueError(f"different HD footprint for {master}")
        elif macro != build.macro_text(arithmetic if master in emit.ARITY else support, master):
            raise ValueError(f"different registered layout for {master}")
    wires, meta = registered.extracted(route, routed, names)
    return wires, dict(meta, mode="extracted", ideal=False)


def design(
    g,
    rows,
    corner="tt",
    *,
    period=None,
    capture=2,
    read_ps=None,
    phase_ps=None,
    high_ps=None,
    drain=None,
    route=None,
    folded=True,
    weak=False,
):
    """Read every output on the same capture edge and at one delay from that edge, in ps."""
    if type(capture) is not int or capture < 1 or len(rows) < 2:
        raise ValueError("need a positive capture index and at least two launches")
    period = emit.PERIOD_PS[corner] if period is None else period
    if type(period) is not int or period < 240:
        raise ValueError("invalid period")
    high = period // 2 if high_ps is None else high_ps
    if type(high) is not int or not 80 < high < period - 80:
        raise ValueError("high and low clock widths must both exceed the 80 ps ramp")
    offset = default_phase(corner, period) if phase_ps is None else phase_ps
    if type(offset) is not int or not high - period + 40 <= offset <= -40:
        raise ValueError("the 80 ps data ramp must fit between clock fall and rise")
    delay = period + period // 4 if read_ps is None else read_ps
    if type(delay) is not int or not 0 < delay < 2 * period:
        raise ValueError("read delay must lie within two periods after the capture root")
    # Preserve the last input during drain clocks. The extra clocks also
    # expose alternative capture indices to diagnostics on this same burst.
    if drain is not None and (type(drain) is not int or drain < capture):
        raise ValueError("need at least one drain clock per capture cycle")
    count = max(capture, 3, (g["depth"] + 3) // 4) if drain is None else drain
    padded = list(rows) + [rows[-1]] * count
    # The external sources below replace the unregistered core sources.
    # Only the registered bench supports the full low phase at short duty.
    d = emit.design(
        g, padded, corner, period=period, high_ps=high, offset_ps=0, folded=folded, weak=weak
    )
    if route is not None and (Path(route) / "regroup.json").is_file():
        from surfing.compile_group import bind_route
        d = bind_route(d, Path(route))
    d["data_offset_ps"] = offset
    source = d["source"]
    if corner == "ss":
        # The first external word is present from t=0. Give it a full low
        # phase before closing the latches, preserving clear and tail times.
        rise = max(source["rise_ps"], period // 2)
        source["stop_ps"] += rise - source["rise_ps"]
        source["rise_ps"] = rise
    if drain is not None:
        # At long periods the normal five-period tail can dominate runtime.
        # Retain the core's depth allowance and measure final quiet explicitly.
        tail = max((10 + 2 * g["depth"]) * emit.PERIOD_PS[corner] // 6, high + 400, delay + 200)
        source["stop_ps"] = source["rise_ps"] + (len(padded) - 1) * period + tail
    core = interface.core(d)
    assembly = interface.attach(d, core)
    graph = assembly["graph"]
    names, lines = registered.terminals(graph, assembly["devices"])
    if route is None:
        wires, meta = estimates(d, graph, names)
    else:
        wires, meta = extracted(Path(route), graph, names, assembly["devices"])
    meta.update(
        cell_area_um2=graph["cell_area_um2"],
        core_cell_area_um2=graph["core_cell_area_um2"],
        boundary_area_um2=graph["boundary_area_um2"],
        cells=len(graph["cells"]),
        output_load_ff=6,
    )
    # emit.layout validates and stages the generated custom masters. The
    # graph above supplies the I/O connections of the registered variant.
    logical = emit.layout(d)
    header = logical["deck"].split("Vclk ", 1)[0].splitlines()
    deck = header + stimulus(d, high) + lines + wires
    watch = sorted(names.values())
    for i in range(0, len(watch), 24):
        deck.append(".save " + " ".join(f"v({v})" for v in watch[i : i + 24]))
    step, stop = d["step_ps"], d["source"]["stop_ps"]
    deck.extend(
        [
            ".save i(vdd)",
            ".control",
            "set num_threads=1",
            ".endc",
            f".tran {step}p {stop}p 0 {step}p",
            ".end",
            "",
        ]
    )
    outputs = range(len(g["outputs"]))
    return dict(
        logical,
        deck="\n".join(deck),
        physical_kinds=graph["physical_kinds"],
        annotation=meta,
        clock_paths=clocking.paths(graph, names, route),
        input_width=emit.launch_ids(g)[-1] + 1,
        invert_inputs=True,
        useful=len(rows),
        cycles=capture,
        read_delay_ps=delay,
        high_ps=high,
        insertion_ps=0,
        capture_q=[f"out{i}" for i in outputs],
        capture_clocks=[names[f"xout{i}:CLK"] for i in outputs],
        roots=[names[f"xb{k}_{pin}"] for k in range(graph["spines"]) for pin in ("0:a", "neg0:in")],
    )


def stage(d, dest):
    run.stage(d, dest)
    hd.stage(dest, d["corner"])
    (dest / "latch.spice").write_text(launch.latch())
