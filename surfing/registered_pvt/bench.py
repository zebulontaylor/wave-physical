"""Use one routed tile for the three SKY130 cell corners."""

from pathlib import Path
import re

from surfing.readout import probe, registered
from surfing.tile.run import CORNERS

HERE = Path(__file__).resolve().parent
ROUTE = HERE.parents[1] / "build/surfing/registered_route/tile_reg"


def at_corner(d, corner, *, rise=200):
    """Retain the extracted devices and replace only the testbench sources and step."""
    supply, temp, _, step = CORNERS[corner]
    src = d["source"]
    period = src["period_ps"]
    words = src["words"]
    offset = d["data_offset_ps"]
    high = d["high_ps"]
    relative = offset - d.get("insertion_ps", 0)
    if rise <= 40 or min(high, period - high) <= 80 or not -period + 40 < relative < 0:
        raise ValueError("overlapping port ramps or invalid phase")
    old = "\n".join(registered.stimulus_lines(words, period, high, offset, 64, 0))
    roots = [rise + j * period for j in range(len(words))]
    lines = ['.include "hd.spice"', '.include "latch.spice"', "Vclk clk 0 PWL(0 0"]
    for t in roots:
        lines.append(f"+ {t-40}p 0 {t+40}p {supply} {t+high-40}p {supply} {t+high+40}p 0")
    lines[-1] += ")"
    lines.append(f"Vclear clear 0 PWL(0 {supply} 100p {supply} 130p 0)")
    lines.extend(registered.routed.launch.drive_word(words, i, roots, offset, 80, supply)
                 for i in range(64))
    stop = src["stop_ps"] + rise - src["rise_ps"]
    deck = d["deck"]
    for a, b in ((old, "\n".join(lines)), (".temp 25", f".temp {temp}"),
                 ("Vdd vdd 0 1.8", f"Vdd vdd 0 {supply}"),
                 (f".tran 5p {src['stop_ps']}p 0 5p", f".tran {step}p {stop}p 0 {step}p")):
        if deck.count(a) != 1:
            raise ValueError("unexpected TT bench")
        deck = deck.replace(a, b)
    return dict(d, deck=deck, supply_v=supply, temperature_c=temp, corner=corner, step_ps=step,
                source=dict(src, rise_ps=rise, stop_ps=stop))


def clock_probe(period, high, phase, route=ROUTE):
    """Keep all capture branches, loads and entire wires on included nets."""
    g, d, devices = registered.source(route)
    names, lines = registered.terminals(g, devices)
    rc, stats = registered.extracted(route, g, names)
    chosen = {n for n in devices if n.startswith(("xk", "xout", "xrx", "xlc", "xspine"))}
    used = {net for n in chosen for net in g["cells"][n][1].values()}
    nodes = {names[p] for net in used for p in g["nets"][net]}
    resistors = [line.split()[1:3] for line in rc if line.startswith("R")]
    while True:
        adjacent = {n for a, b in resistors if a in nodes or b in nodes for n in (a, b)}
        if adjacent <= nodes:
            break
        nodes.update(adjacent)
    header = d["deck"].split("Vclk ", 1)[0].splitlines()
    words = [0] * 3
    net = header + registered.stimulus_lines(words, period, high, phase, 64, 40)
    net.extend(line for name, line in zip(devices, lines, strict=True) if name in chosen)
    for line in rc:
        tag, a, b, value = line.split()
        if a in nodes or b in nodes:
            net.append(" ".join((tag, a if a in nodes else "0", b if b in nodes else "0", value)))
    for n in sorted(used - {"clk", "clear"}):
        driver, = [p for p, k in g["nets"][n].items() if k == "output"]
        if driver.split(":")[0] not in chosen:
            if not re.fullmatch(r"[nt]\d+", n):
                raise ValueError(f"missing clock driver on {n}")
            net.append(f"Vquiet{n} {names[driver]} 0 0")
    clocks = [f"pin_xout{i}_clk" for i in range(40)]
    net.extend(f".save v({pin})" for pin in ["clk", *clocks])
    stop = 200 + 4 * period
    net.extend([".control", "set num_threads=1", ".endc", f".tran 5p {stop}p 0 5p", ".end", ""])
    return dict(d, deck="\n".join(net), source=dict(d["source"], words=words, period_ps=period,
                stop_ps=stop), high_ps=high, annotation=stats, data_offset_ps=phase,
                selected=len(chosen), capture_clocks=clocks)


def design(mode, corner, period, high, phase, rise, *, stress=False):
    if mode == "launch":
        d = probe.pilot(ROUTE, period, high, phase)
    elif mode == "clock":
        d = clock_probe(period, high, phase)
    elif mode == "tile":
        d = registered.circuit(ROUTE, period, high, phase, stress=stress)
    else:
        raise ValueError("unknown probe")
    return at_corner(d, corner, rise=rise)


def simulate(d, work):
    registered.dot.stage(d, work)
    registered.hd.stage(work, d["corner"])
    (work / "latch.spice").write_text(registered.routed.launch.latch())
    registered.dot.simulate(work)


def add_spares(d):
    """Attach an unloaded HD inverter directly at each single-sink clock leaf."""
    bits = [i for i in range(40) if i % 10 in (6, 9)]
    deck = d["deck"]
    if deck.count(".control\n") != 1 or "Xspare" in deck or d.get("spare_bits"):
        raise ValueError("expected one unmodified capture bank")
    cells = []
    for i in bits:
        pin = f"pin_xout{i}_clk"
        if f"Xout{i} {pin} " not in deck:
            raise ValueError("wrong DFF clock pin")
        cells.append(f"Xspare{i} {pin} 0 0 vdd vdd spare{i} clkinv_2")
    return dict(d, deck=deck.replace(".control\n", "\n".join(cells + [".control", ""])),
                spare_bits=bits)
