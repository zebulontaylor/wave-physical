"""Drive a routed SKY130 clock from a small, finite-slew HD input."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.readout import registered as reg, probe, liberty
from surfing.tile import trace

# TT pin capacitances in fF and cell areas in um^2.
CAP = {"clkbuf_4": 2.106, "clkinv_2": 5.174, "clkinv_4": 10.218, "bufinv_16": 6.784, "dlxtn_1": 1.745}
AREA = {"clkbuf_4": 7.5072, "clkinv_2": 5.0048, "bufinv_16": 30.0288}

MAX_LOAD = {"clkbuf_4": 517.283, "clkinv_2": 395.518, "bufinv_16": 1509.714}
# Smallest max_transition across the selected driver and clkbuf_4 pins, in ps.
MAX_SLEW = 1498.258


def carry_words():
    """Swapping rows and columns flips every sum between 511 and 512."""
    return [
        0,
        0xFFFFFFFFFFFFFFFF,
        0x0DEF0DFE07FE07EF,
        0x0DEF0DFE07EF07FE,
        0x0DFE0DEF07EF07FE,
        0x0DFE0DEF07FE07EF,
    ]


def selected_wires(g, names, wires, nets):
    # Retain the full resistor component for each selected net. Coupling to
    # omitted neighbors sees ground in this fixture only.
    nodes = {names[pin] for net in nets for pin in g["nets"][net]}
    rc = [line.split() for line in wires]
    previous = 0
    while previous != len(nodes):
        previous = len(nodes)
        for label, a, b, value in rc:
            if label.startswith("R") and (a in nodes or b in nodes):
                nodes.update((a, b))
    for label, a, b, value in rc:
        if a in nodes or b in nodes:
            yield " ".join((label, a if a in nodes else "0", b if b in nodes else "0", value))


def boundary(route, period, high, phase, *, tail=700):
    """Keep the launch probe and clock all output flops with the SR outputs held at zero."""
    g, d, devices = reg.source(route)
    names, lines = reg.terminals(g, devices)
    wires, stats = reg.extracted(route, g, names)
    cells = {
        name: line
        for name, line in zip(devices, lines, strict=True)
        if probe.selected(name) or re.fullmatch(r"x(?:(?:k\d_)?cap\w+|k\d_load\d+|out\d+)", name)
    }
    nets = {net for name in cells for net in g["cells"][name][1].values()}
    bits = len(d["graph"]["outputs"])
    width = 64 if bits == 40 else 32
    static = [f"q{i}" for i in range(bits)]
    for net in nets:
        (driver,) = [p for p, role in g["nets"][net].items() if role == "output"]
        if net in static:
            if not driver.startswith("xrx") or names[driver] != net:
                raise ValueError(f"expected an SR output on {net}")
        elif net not in g["ports"] and driver.split(":")[0] not in cells:
            raise ValueError(f"floating driver at {net}")
    words = [0, (1 << width) - 1, 0]
    stop = 200 + len(words) * period + tail
    deck = d["deck"].split("Vclk ", 1)[0].splitlines()
    deck.extend(reg.stimulus_lines(words, period, high, phase, width, bits))
    deck.extend(f"Vstatic{i} {pin} 0 0" for i, pin in enumerate(static))
    deck.extend(cells.values())
    deck.extend(selected_wires(g, names, wires, nets))
    watch = sorted(
        names[p]
        for net in nets
        for p in g["nets"][net]
        if re.fullmatch(
            r"clk|f\d+|lat\d+|d\d+|pin_xl\d+_(?:gate_n|d)|pin_xtx\d+_d|pin_xb\d_(?:0_a|neg0_in)|pin_xout\d+_clk",
            names[p],
        )
    )
    for i in range(0, len(watch), 24):
        deck.append(".save " + " ".join(f"v({pin})" for pin in watch[i : i + 24]))
    deck.extend([".control", "set num_threads=1", ".endc", f".tran 5p {stop}p 0 5p", ".end", ""])
    return dict(
        d,
        annotation=stats,
        deck="\n".join(deck),
        source=dict(d["source"], words=words, period_ps=period, stop_ps=stop),
        data_offset_ps=phase,
        high_ps=high,
        selected=len(cells),
        roots=[name for name in watch if name.startswith("pin_xb")],
        capture_clocks=[f"pin_xout{i}_clk" for i in range(bits)],
    )


def screen(route, period, high):
    """Load the first-stage devices with their routed output nets and TT pin capacitors."""
    g, d, devices = reg.source(route)
    names, lines = reg.terminals(g, devices)
    wires, stats = reg.extracted(route, g, names)
    netlist = dict(zip(devices, lines, strict=True))
    nets = {"clk"}
    kept = []
    for pin, role in g["nets"]["clk"].items():
        if role == "input":
            inst = pin.split(":")[0]
            kept.append(netlist[inst])
            net = g["cells"][inst][1]["X"]
            nets.add(net)
            for sink, direction in g["nets"][net].items():
                if direction == "input":
                    kind = g["cells"][sink.split(":")[0]][0]
                    if kind not in ("dlxtn_1", "clkinv_4"):
                        raise ValueError(f"unexpected second-stage load {sink}")
                    kept.append(f"Cload{len(kept)} {names[sink]} 0 {CAP[kind]}f")
    kept.extend(selected_wires(g, names, wires, nets))
    words = [0] * 3
    stop = 200 + period * len(words) + 600
    deck = d["deck"].split("Vclk ", 1)[0].splitlines()
    deck.extend(reg.stimulus_lines(words, period, high, 0, 0, 0))
    deck.extend(kept)
    watch = sorted(nets) + stats["clock"]["pin_names"]
    deck.extend(
        [
            ".save i(vdd) " + " ".join(f"v({s})" for s in watch),
            ".control",
            "set num_threads=1",
            ".endc",
            f".tran 2p {stop}p 0 2p",
            ".end",
            "",
        ]
    )
    return dict(
        d,
        source=dict(d["source"], period_ps=period, words=words, stop_ps=stop),
        deck="\n".join(deck),
        annotation=stats,
        high_ps=high,
        step_ps=2,
    )


def attach(d, count, insertion=0, feed_ff=4):
    """Keep clk as the source reference. Only the last stage drives the extracted port."""
    if count < 0 or feed_ff <= 0:
        raise ValueError("use nonnegative driver count and positive feeder capacitance")
    rows = d["deck"].splitlines()
    route = [i for i, s in enumerate(rows) if s.startswith(("Crc", "Rrc")) and "clk" in s.split()[1:3]]
    if not any(rows[i].startswith("Rrc") for i in route):
        raise ValueError("no clock route")
    for i in route:
        rows[i] = re.sub(r"\bclk\b", "port_clk", rows[i])
    if any(line.startswith(("X", "R", "C")) and "clk" in line.split()[1:] for line in rows):
        raise ValueError("direct load bypasses the driver")
    # Hmeter reports the current through a zero-volt branch in V/A. Its
    # unloaded output keeps the binary trace compatible with the shared reader.
    parts = [
        "Vsense vdd rail 0",
        "Hmeter amps 0 Vsense 1",
        "Csrc0 clk 0 1f",
        "Rsrc clk pr 20",
        "Csrc1 pr 0 1f",
    ]
    if count:
        parts += [
            "Xpre pr 0 0 rail rail mid clkinv_2",
            "Cmid0 mid 0 1f",
            "Rmid mid final_in 20",
            "Cmid1 final_in 0 1f",
        ]
        parts.extend(f"Xdriver{i} final_in 0 0 rail rail drive bufinv_16" for i in range(count))
    else:
        parts.append("Xweak pr 0 0 rail rail drive clkbuf_4")
    parts += [
        f"Centry0 drive 0 {feed_ff / 2:g}f",
        f"Rentry drive port_clk {10 * feed_ff}",
        f"Centry1 port_clk 0 {feed_ff / 2:g}f",
        ".save v(amps) v(pr) v(drive) v(port_clk)" + (" v(mid) v(final_in)" if count else ""),
    ]
    if "selected" in d:
        parts.append(".save " + " ".join(f"v({p})" for p in d["annotation"]["clock"]["pin_names"]))
    idx = rows.index(".control")
    rows[idx:idx] = parts
    return dict(d, deck="\n".join(rows) + "\n", insertion_ps=insertion, count=count, feed_ff=feed_ff)


def hardware(count, feed_ff, wire_and_pins, cap=CAP, max_load=MAX_LOAD):
    cells = dict(clkinv_2=1, bufinv_16=count) if count else dict(clkbuf_4=1)
    first = "clkinv_2" if count else "clkbuf_4"
    last = "bufinv_16" if count else "clkbuf_4"
    return dict(
        cells=cells,
        cell_area_um2=round(sum(AREA[k] * v for k, v in cells.items()), 4),
        source_load_ff=round(2 + cap[first], 3),
        intermediate_load_ff=round(2 + cap["bufinv_16"] * count, 3) if count else None,
        output_load_ff=round(feed_ff + wire_and_pins, 5),
        intermediate_limit_ff=max_load[first] if count else None,
        output_limit_ff=max_load[last],
        feeder_ff=feed_ff,
        feeder_ohm=10 * feed_ff,
    )


def clocks(d, t, s, pins):
    """Measure skew across the pins on each launch, never across different launches."""
    vdd = d["supply_v"]
    roots = reg.replay.roots(d)
    marks, rises, falls, faults = [], [], [], []
    for name in pins:
        marks.append(trace.edges(t, s[name], vdd / 2))
        for level in (0.1, 0.5, 0.9):
            edges = trace.edges(t, s[name], vdd * level)
            if [bit for _, bit in reg.transitions(edges)] != [1, 0] * len(roots):
                faults.append([name, level])
        slew = reg.slews(t, s[name], vdd)
        rises.extend(slew[: len(roots)])
        falls.extend(slew[len(roots) :])
    times = list(zip(*(e["rise_ps"] for e in marks), strict=True))
    return dict(
        pins=len(pins),
        delay_ps=reg.span([x - ref for edge, ref in zip(times, roots, strict=True) for x in edge]),
        skew_ps=reg.span([max(edge) - min(edge) for edge in times]),
        interval_ps=reg.span(
            [end - start for e in marks for start, end in zip(e["rise_ps"], e["rise_ps"][1:])]
        ),
        high_ps=reg.span([width for e in marks for width in trace.widths(e)]),
        low_ps=reg.span(
            [a - b for e in marks for a, b in zip(e["rise_ps"][1:], e["fall_ps"][:-1], strict=True)]
        ),
        rise_slew_ps=reg.span(rises),
        fall_slew_ps=reg.span(falls),
        peak_v=reg.span([v for e in marks for v in e["peak_v"]]),
        bad_crossings=faults,
    )


def meets_limits(hardware, metrics, intermediate, max_slew=MAX_SLEW):
    # Apply one final cell's limit to the entire load, even for parallel copies.
    if hardware["output_load_ff"] > hardware["output_limit_ff"]:
        return False
    if intermediate and (
        hardware["intermediate_load_ff"] > hardware["intermediate_limit_ff"]
        or max(intermediate) > max_slew
    ):
        return False
    return all(
        not row["bad_crossings"] and max(row["rise_slew_ps"] + row["fall_slew_ps"]) <= max_slew
        for row in metrics.values()
    )


def samples(d, dest):
    if (dest / "run.sp").read_text() != d["deck"]:
        raise ValueError("different driver deck")
    log = (dest / "run.log").read_text()
    if re.search("warning|error|abort", log, re.I) or "No. of Data Rows" not in log:
        raise ValueError("check ngspice diagnostics")
    return trace.read_raw(dest / "trace.raw", d["source"]["stop_ps"])


def measure(d, t, s, *, cap=CAP, max_load=MAX_LOAD, max_slew=MAX_SLEW):
    vdd = d["supply_v"]
    amps = s["amps"]
    energy = vdd * sum((b - a) * (x + y) / 2 for a, b, x, y in zip(t, t[1:], amps, amps[1:]))
    port = d["annotation"]["clock"]
    groups = dict(
        source=["clk"],
        input=["pr"],
        final_output=["drive"],
        port=["port_clk"],
        buffers=port["pin_names"],
    )
    if "selected" in d or "capture_clocks" in d:
        width = 64 if d["name"] == "tile" else 32
        groups["close"] = [f"pin_xl{i}_gate_n" for i in range(width)]
    if "capture_clocks" in d:
        caps = d["capture_clocks"]
        groups["capture"] = caps
        groups["early"] = [p for i, p in enumerate(caps) if i % 10 < 7]
        groups["late"] = [p for i, p in enumerate(caps) if i % 10 >= 7]
    metrics = {name: clocks(d, t, s, pins) for name, pins in groups.items()}
    source = metrics["source"]
    if (
        source["delay_ps"] != [0, 0]
        or source["high_ps"] != [d["high_ps"]] * 2
        or source["rise_slew_ps"] != [48, 48]
        or source["fall_slew_ps"] != [48, 48]
    ):
        raise ValueError("wrong generator waveform")
    if d["count"]:
        for node in ("mid", "final_in"):
            for limit in (0.1, 0.5, 0.9):
                edges = trace.edges(t, s[node], vdd * limit)
                if [b for _, b in reg.transitions(edges)] != [0, 1] * len(d["source"]["words"]):
                    raise ValueError(f"incomplete inverted pulse at {node}")
    load = round(port["cap_ff"] + port["sinks"] * cap["clkbuf_4"], 5)
    hardware_row = hardware(d["count"], d["feed_ff"], load, cap, max_load)
    intermediate = reg.span(reg.slews(t, s["final_in"], vdd)) if d["count"] else None
    return dict(
        hardware=hardware_row,
        clocks=metrics,
        intermediate_slew_ps=intermediate,
        energy_pj=round(energy, 6),
        passed=meets_limits(hardware_row, metrics, intermediate, max_slew),
    )


def pulse_slack(group):
    # Only the CLK table applies with the SR outputs held low. D slew is
    # immaterial to its two minimum-width constraints.
    slew = reg.span(group["rise_slew_ps"] + group["fall_slew_ps"])
    budget = liberty.capture([10, 80], slew)
    return {level: round(group[level + "_ps"][0] - budget[level], 3) for level in ("high", "low")}


def collect(d, dest):
    drive = measure(d, *samples(d, dest))
    raw = dest / "trace.raw"
    with raw.open("rb") as stream:
        version = re.search(rb"ngspice-[\d.]+", stream.read(512))[0].decode()
    if "selected" in d:
        result = probe.collect(d, dest)
        result["passed"] = result["launch"]["passed"]
        result.update(
            insertion_ps=d["insertion_ps"],
            source=d["source"],
            ngspice=version,
            step_ps=5,
            hd_sha256=reg.hd.digest(dest / "hd.spice"),
        )
        if "capture_clocks" in d:
            result["pulse_slack_ps"] = pulse_slack(drive["clocks"]["capture"])
            result["passed"] &= min(result["pulse_slack_ps"].values()) >= 0
    elif "capture_clocks" in d:
        result = reg.collect(d, dest)
    else:
        meta = d["annotation"]
        result = dict(
            route=meta["route"],
            spef_sha256=meta["spef_sha256"],
            deck_sha256=reg.replay.digest(d["deck"].encode()),
            hd_sha256=reg.hd.digest(dest / "hd.spice"),
            samples_sha256=trace.payload_sha256(raw),
            ngspice=version,
            step_ps=d["step_ps"],
            period_ps=d["source"]["period_ps"],
            high_ps=d["high_ps"],
            sinks=meta["clock"]["sinks"],
            passed=True,
        )
    result["driver"] = drive
    result["passed"] &= drive["passed"]
    (dest / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("route", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("--period", type=int, default=640)
    p.add_argument("--high", type=int, default=303)
    p.add_argument(
        "--count", type=int, default=1, help="parallel bufinv_16 outputs, zero selects a weak clkbuf_4"
    )
    p.add_argument("--feed-ff", type=int, default=4, help="unrouted feeder capacitance at 10 ohms/fF")
    p.add_argument(
        "--insertion",
        type=int,
        default=0,
        help="fixed ps charged to data and readout relative to generator",
    )
    p.add_argument(
        "--phase",
        type=int,
        default=-135,
        help="data transition center in ps relative to generator plus insertion",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true")
    mode.add_argument("--launch", action="store_true")
    mode.add_argument("--boundary", action="store_true")
    traffic = p.add_mutually_exclusive_group()
    traffic.add_argument("--carry", action="store_true", help="alternate 511 and 512 on all four sums")
    traffic.add_argument(
        "--stress", action="store_true", help="apply the nine transfer vectors to the full tile"
    )
    p.add_argument("--simulate", action="store_true")
    a = p.parse_args()
    if not 80 < a.high < a.period - 80 or not 0 <= a.insertion < a.period:
        p.error("invalid source duty or insertion")
    if (a.stress or a.carry) and not a.full:
        p.error("--stress and --carry require --full")
    if a.full:
        design = reg.circuit(
            a.route,
            a.period,
            a.high,
            a.phase + a.insertion,
            stress=a.stress,
            vectors=carry_words() if a.carry else None,
        )
    elif a.launch or a.boundary:
        bench = boundary if a.boundary else probe.pilot
        design = bench(a.route, a.period, a.high, a.phase + a.insertion)
    else:
        design = screen(a.route, a.period, a.high)
    d = attach(design, a.count, a.insertion, a.feed_ff)
    if a.simulate:
        reg.simulate(d, a.dest)
    result = collect(d, a.dest)
    print(result["driver"]["clocks"]["port"])
    print(result.get("launch"), result.get("output", {}).get("margin_ps"), result.get("errors", {}))
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
