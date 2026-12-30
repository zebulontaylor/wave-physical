"""Simulate the clock, tap and fanout wires from a surfing route proxy."""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
import json
from math import ceil, isclose, isfinite
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing import sweep
from surfing.layout.deck import remap, shared
from surfing.pulses.chain import spine
from surfing.tile.shared import stage
from surfing.tile.trace import edges, read_raw, widths
from surfing.tree.pins import metal_loads
from surfing.tree.tree import BRANCH_FF, BRANCH_WN, LEAF_FF, LEAF_WN, MET2, PAD_FF
from surfing.wires.report import extract

WIRES = sweep.BUILD / "wires"
BUILD = sweep.BUILD / "tree"
ROOTS = [200, 1200]
VDD, STEP, STOP = 1.8, 5, 4601


def clock_net(name):
    return name == "clk" or name.startswith(("b", "p", "xb"))


def wiring(spef, nets):
    """Retain the resistor trees and coupling between included clock nets.

    OpenRCX lists a coupling cap on both nets and can list the other net
    first. Determine the local endpoint from the resistor connectivity.
    """
    extract(spef, nets)
    head, *sections = spef.split("\n*D_NET ")
    names = dict(re.findall(r"^(\*\d+) (\w+)$", head, re.M))
    selected = {net for net, pins in nets.items() if clock_net(net) and len(pins) > 1}
    nodes = {}
    ground, coupling = defaultdict(float), defaultdict(list)
    lines = []
    for section in sections:
        ident = section.split(maxsplit=1)[0]
        if names.get(ident, ident) not in selected:
            continue
        conn, rc = section.split("*CAP\n")
        caps, resistors = rc.split("*RES\n")
        pins = {}
        for line in conn.splitlines()[2:]:
            pin = line.split()[1]
            base, sep, suffix = pin.partition(":")
            pins[pin] = names.get(base, base)+sep+suffix
        local = set()
        for line in resistors.split("*END")[0].splitlines():
            _, a, b, r = line.split()
            for p in (a, b):
                if p not in local:
                    local.add(p)
                    if p in nodes:
                        raise ValueError(f"SPEF node on multiple nets: {p}")
                    nodes[p] = pins.get(p, f"junction{len(nodes)}").replace(":", "_")
            if not isfinite(float(r)) or float(r) <= 0:
                raise ValueError("nonpositive or invalid SPEF resistance")
            lines.append(f"R{len(lines)} {nodes[a]} {nodes[b]} {r}")
        for line in caps.splitlines():
            _, *ends, cap = line.split()
            value = float(cap)
            if not isfinite(value) or value < 0 or len(set(ends) & local) != 1:
                raise ValueError(f"invalid capacitance {line}")
            if len(ends) == 2:
                coupling[tuple(sorted(ends))].append(value)
            else:
                ground[ends[0]] += value
    kept = 0
    for (a, b), values in coupling.items():
        if a in nodes and b in nodes:
            if len(values) != 2 or values[0] != values[1]:
                raise ValueError("inconsistent coupling capacitor")
            if values[0]:
                lines.append(f"C{len(lines)} {nodes[a]} {nodes[b]} {values[0]}p")
                kept += 1
        else:
            if len(values) != 1:
                raise ValueError("unexpected repeated external capacitor")
            ground[a if a in nodes else b] += values[0]
    for node, cap in ground.items():
        if cap:
            lines.append(f"C{len(lines)} {nodes[node]} 0 {cap:.12g}p")
    if len(set(nodes.values())) != len(nodes):
        raise ValueError("aliased SPICE nodes")
    return lines, dict(nets=len(selected), internal_coupling_caps=kept,
                       resistors=sum(row[0] == "R" for row in lines),
                       grounded_cap_ff=round(sum(ground.values())*1000, 3))


def routed_delays(ladder, taps):
    """Expand the expected ladder so every routed delay connection is checked."""
    if len(set(taps)) != len(taps):
        raise ValueError("duplicate routed pulse extension")
    for name in taps:
        if not re.fullmatch(r"xb\d+_\d+", name) or name not in ladder:
            raise ValueError(f"missing routed tap {name}")
        mid, end = name+"_mid", name+"_end"
        stop = ladder[name][1]
        ladder[name][1] = end
        ladder["xdelay1_"+name] = [stop, mid, "vdd", "inv", "wn=0.7"]
        ladder["xdelay2_"+name] = [mid, end, "vdd", "inv", "wn=0.7"]


def network(graph, incident=None):
    """Reconnect the tap and tree transistors to their physical pin names."""
    cells = graph["cells"]
    depth = sum(kind == "surf_tap" for kind, _ in cells.values())//4
    wn = graph.get("wn", .8)
    aliases = {pin: alias for alias, (_, pin) in graph["branches"].items()
               if re.fullmatch(r"f\d+", alias)}
    ladder = {}
    for k in range(4):
        fragment = spine(depth, prefix=f"b{k}_", wn=wn, short=True)
        for row in fragment.lower().splitlines():
            if row.startswith("x"):
                name, rest = row.split(" ", 1)
                ladder[name] = rest.split()
    routed_delays(ladder, graph.get("stretch_taps", ()))
    pins, taps, lines = {}, {}, []
    by_leaf = defaultdict(list)
    for name, (kind, conn) in cells.items():
        if "fast" in conn or "launch" in conn:
            port = "fast" if "fast" in conn else "launch"
            cap = PAD_FF*(1 if port == "fast" else 2)
            leaf = conn[port]
            pin = f"{name}_{port}"
            alias = aliases.pop(f"{name}:{port}")
            if graph["branches"][alias][0] != leaf:
                raise ValueError(f"wrong distribution leaf for {alias}")
            pins[alias] = (pin, leaf)
            by_leaf[leaf].append(cap)
            if incident:
                master = graph.get("physical_kinds", {}).get(name, kind)
                cap = round(cap + incident[master], 6)
            lines.append(f"Cload{name} {pin} 0 {cap}f")
        elif kind in ("inv", "surf_tap", "tree_inv"):
            ports = ["in", "out"] if kind != "surf_tap" else ["a", "b", "y"]
            if kind == "tree_inv":
                width = BRANCH_WN if re.fullmatch(r"xp\d+_\d+_b\d+", name) else LEAF_WN
            else:
                spec = ladder.pop(name)
                if spec[:-3] != [conn[p] for p in ports] or spec[-2] != kind:
                    raise ValueError(f"backbone mismatch on {name}")
                width = float(spec[-1].split("=")[1])
            pinspec = " ".join(f"{name}_{p}" for p in ports)
            cell = "inv" if kind == "tree_inv" else kind
            lines.append(f"{name} {pinspec} vdd {cell} wn={width}")
            if kind == "surf_tap":
                taps[conn["y"]] = f"{name}_y"
    launches = sum("launch" in conn for _, conn in cells.values())
    if ladder or aliases or launches != 64 or len(taps) != depth*4:
        raise ValueError("need a complete 2×2 tile timing network")
    if not graph.get("topology") and (set(pins) != {f"f{i}" for i in range(2000)} or depth != 17):
        raise ValueError("incomplete baseline tile")
    pad_ff = 0
    for name, (kind, conn) in cells.items():
        if not kind.startswith("pad"):
            continue
        slots = 8-round(sum(by_leaf[conn["a"]])/PAD_FF)
        if slots <= 0:
            raise ValueError(f"padding on full leaf {name}")
        cap = slots*(PAD_FF+10*MET2[1])
        lines.append(f"{name} {name}_a 0 {cap:.9g}f")
        pad_ff += cap
    if not isclose(pad_ff, (len(taps)*64-len(pins)-launches)*(PAD_FF+10*MET2[1])):
        raise ValueError("changed padding topology")
    return lines, taps, pins


def boost_cells(cells, caps, tap_budget=48):
    """Add parallel devices on the original wires. Price every added driver.

    The short launch pulse has less time to charge a net. Work from the pins
    back to each tap so a stronger leaf also counts against the branch load.
    """
    gain = defaultdict(lambda: 1)
    depth = sum(bool(re.fullmatch(r"b0_\d+", net)) for net in caps)
    banks = sum(bool(re.fullmatch(r"b\d+_0", net)) for net in caps)
    if not depth or banks not in (1, 4):
        raise ValueError("need one dot-product spine or four tile spines")
    for k in range(banks):
        for j in range(depth):
            tree = f"p{k}_{j}_"
            tap = f"b{k}_{j}"
            limits = (40, 55, 25) if j == 0 else (64, 80, tap_budget)
            for i in range(8):
                leaf = f"{tree}l{i}"
                load = caps[leaf]["cap_ff"]+8*PAD_FF
                gain[leaf] = ceil(load/limits[0])
            for b in range(2):
                branch = f"{tree}b{b}"
                load = caps[branch]["cap_ff"]+LEAF_FF*sum(gain[f"{tree}l{i}"]
                                                          for i in range(4*b, 4*b+4))
                gain[branch] = ceil(load/limits[1])
            load = caps[tap]["cap_ff"]+BRANCH_FF*sum(gain[f"{tree}b{b}"] for b in range(2))
            gain[tap] = ceil(load/limits[2])
    return repeat_drivers(cells, {k: v for k, v in gain.items() if v > 1})


def repeat_drivers(cells, gain):
    """Tie extra copies to the same external pins as the original driver."""
    from surfing.area.estimate import footprints
    footprint = footprints(SURF/"layout/support.lef", {"tap": "surf_tap", "inv": "tree_inv"})
    rows = {line.split()[0].lower(): line for line in cells if line[:1].lower() == "x"}
    added = []
    area = 0.
    for net, n in gain.items():
        if not re.fullmatch(r"(?:b\d+_\d+|p\d+_\d+_[bl]\d+)", net) or type(n) != int or n < 2:
            raise ValueError(f"invalid driver multiplicity on {net}")
        for i in range(1, n):
            original = rows["x"+net]
            added.append(f"xcopy{i}_{original}")
            area += footprint["tap" if net.startswith("b") else "inv"]["area_um2"]
    cells.extend(added)
    return dict(copies=len(added), area_um2=round(area, 6), gains=gain)


def physical_drivers(cells, graph):
    """Recreate the multiplicity encoded by the routed layout masters."""
    observed = {}
    for instance, (kind, ports) in graph["cells"].items():
        if kind not in ("tree_inv", "surf_tap"):
            continue
        master = graph["physical_kinds"][instance]
        if master != kind:
            match = re.fullmatch(kind + r"_([23])x", master)
            if not match:
                raise ValueError(f"unknown drive strength at {instance}")
            net = ports["out" if kind == "tree_inv" else "y"]
            if instance != f"x{net}":
                raise ValueError(f"unexpected driver on {net}")
            observed[net] = int(match[1])
    if observed != graph["boost"]:
        raise ValueError("physical drive strengths disagree with graph")
    return repeat_drivers(cells, observed)


def extracted_cells(cells, gains):
    """Replace parallel schematic copies with the corresponding extracted macro."""
    mapped = []
    seen = set()
    for line in cells:
        if line.startswith("xcopy"):
            continue
        if line.startswith("x"):
            name = line.split()[0][1:]
            line = remap(line)
            if name in gains:
                count = gains[name]
                if count not in (2, 3):
                    raise ValueError(f"no {count}× layout at {name}")
                line += f"_{count}x"
                seen.add(name)
        mapped.append(line)
    if seen != gains.keys():
        raise ValueError("missing layout driver")
    return mapped


SIZES = (50, 55, 70, 80, 95, 115, 130)


def libraries(layout, drive=False, profile=()):
    if layout:
        files = ["support.spice", "boost.spice"]
        if drive or 130 in profile:
            files.append("drive.spice")
        if 115 in profile:
            files.append("taper.spice")
        if {50, 55}.intersection(profile):
            files.append("weak.spice")
        return {name: shared((SURF/"layout"/name).read_text())
                for name in files}
    return {"chain.spice": (SURF/"pulses/chain.spice").read_text()}


def size_ladder(cells, taper, drive, *, front=.8, pairs=2, profile=()):
    """Choose fixed-footprint inverter pairs. A profile repeats its last width."""
    if front not in (.7, .8):
        raise ValueError("only 0.7 and 0.8 µm launch tapers are supported")
    if pairs < 1:
        raise ValueError("need at least one launch inverter pair")
    if profile and (taper or drive or any(n not in SIZES for n in profile)):
        raise ValueError("select one supported ladder profile")
    changed = 0
    depth = 0
    for i, line in enumerate(cells):
        gate = re.match(r"xb\d+_(neg|clk)(\d+) ", line.lower())
        if not gate:
            continue
        stage = int(gate[2])-int(gate[1] == "clk")
        depth = max(depth, stage+1)
        if profile:
            width = profile[min(stage, len(profile)-1)]/100
        else:
            width = (front if taper else None) if stage < pairs else (1.3 if drive else None)
        if width is None:
            continue
        if " inv wn=" in line:
            cells[i] = line.rsplit("=", 1)[0]+f"={width}"
        elif line.endswith((" inv_080", " inv_095")):
            cells[i] = line.rsplit("_", 1)[0]+f"_{round(width*100):03d}"
        else:
            raise ValueError(f"unrecognized backbone cell {line}")
        changed += cells[i] != line
    result = dict(taper=taper, drive=drive, changed=changed, area_um2=0)
    if front != .8:
        result["front"] = front
    if pairs != 2:
        result["pairs"] = pairs
    if profile:
        if len(profile) > depth:
            raise ValueError("profile extends beyond the timing ladder")
        result["widths_nm"] = [10*n for n in profile]
    return result


def double_spine(cells):
    """Strengthen the ladder after the two input fanout levels."""
    from surfing.area.estimate import footprints
    copies = []
    for line in cells:
        match = re.match(r"xb\d+_(neg|clk)(\d+) ", line.lower())
        if match:
            stage = int(match[2]) - int(match[1] == "clk")
            if stage >= 2:
                copies.append("xparallel_"+line)
    cells.extend(copies)
    area = footprints(SURF/"layout/support.lef", {"inv": "inv"})["inv"]["area_um2"]
    return dict(copies=len(copies), area_um2=round(area*len(copies), 6))


def stretch_pulses(cells, *, tx=False):
    """Delay the logic taps' falling edges, or just the launch taps with tx=True."""
    from surfing.area.estimate import footprints
    added = []
    wire_ff = 5*MET2[1]
    for i, line in enumerate(cells):
        match = re.match(r"xb\d+_(\d+) ", line)
        if not match or (int(match[1]) == 0) != tx:
            continue
        name, start, stop, tail = line.split(" ", 3)
        if not tail.endswith("surf_tap wn=2.4"):
            raise ValueError(f"unexpected pulse shaper at {name}")
        mid, end = name+"_mid", name+"_end"
        added.extend([f"xdelay1_{name} {stop} {mid} vdd inv wn=0.7",
                      f"xdelay2_{name} {mid} {end} vdd inv wn=0.7",
                      f"Cdelay1_{name} {mid} 0 {wire_ff}f",
                      f"Cdelay2_{name} {end} 0 {wire_ff}f"])
        cells[i] = f"{name} {start} {end} {tail}"
    cells.extend(added)
    count = len(added)//2
    area = footprints(SURF/"layout/support.lef", {"inv": "inv"})["inv"]["area_um2"]
    return dict(inverters=count, area_um2=round(area*count, 6), wire_ff=round(count*wire_ff, 6))


def ladder_split(rows):
    """Apply opposite 25 mV threshold shifts across the two tile rows."""
    offsets = {}
    for row in rows:
        gate = re.match(r"(x(?:parallel_x)?b([0-3])_(?:clk|neg)\d+) ", row)
        if not gate:
            continue
        shift = .025 if int(gate[2]) < 2 else -.025
        if " inv wn=" in row:
            devices = ("xn.mfet", "xp.mfet")
        elif row.endswith((" inv_050", " inv_080", " inv_095")):
            devices = ("m1", "m0")
        elif row.endswith((" inv_055", " inv_070", " inv_115", " inv_130")):
            devices = ("m0", "m1")
        else:
            raise ValueError(f"unrecognized ladder device at {gate[1]}")
        for device, value in zip(devices, (shift, -shift), strict=True):
            offsets[f"@m.{gate[1]}.{device}[delvto]"] = value
    if not offsets:
        raise ValueError("missing timing ladder")
    return offsets


def deck(path, boost=False, tap_budget=48, layout=False, double=False, stretch=False, split=False,
         taper=False, drive=False, front=.8, pin_metal=False, stretch_tx=False, pairs=2, profile=()):
    summary = json.loads((path/"results.json").read_text())
    for name in ("graph.json", "routed.spef"):
        if sha256((path/name).read_bytes()).hexdigest() != summary["sha256"][name]:
            raise ValueError(f"route hash mismatch for {name}")
    graph = json.loads((path/"graph.json").read_text())
    spef = (path/"routed.spef").read_text()
    wire, stats = wiring(spef, graph["nets"])
    if pin_metal:
        stats["pin_metal"] = metal_loads(graph.get("physical_kinds", {}).values())
    cells, taps, pins = network(graph, stats.get("pin_metal", {}).get("incident_ff"))
    if graph.get("stretch_taps"):
        if stretch or stretch_tx:
            raise ValueError("route already contains pulse extensions")
        stats["physical_stretch"] = dict(taps=graph["stretch_taps"],
                                         inverters=2*len(graph["stretch_taps"]))
    if stretch:
        # Each strapped set shares one delayed input.
        stats["stretch"] = stretch_pulses(cells)
    if stretch_tx:
        stats["stretch_tx"] = stretch_pulses(cells, tx=True)
    if graph.get("boost"):
        if boost:
            raise ValueError("route already includes parallel drivers")
        stats["physical_boost"] = physical_drivers(cells, graph)
    elif boost:
        caps, _ = extract(spef, graph["nets"])
        stats["boost"] = boost_cells(cells, caps, tap_budget)
    if layout:
        gain = stats.get("boost", stats.get("physical_boost", {})).get("gains", {})
        cells = extracted_cells(cells, gain)
        stats["extracted_cells"] = True
    if drive or taper or profile:
        stats["sizing"] = size_ladder(cells, taper, drive, front=front, pairs=pairs, profile=profile)
    if double:
        stats["double_spine"] = double_spine(cells)
    body = ["SPEF timing distribution", ".option scale=1u klu", ".temp 25",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"', '.include "and.spice"',
            *(f'.include "{name}"' for name in libraries(layout, drive, profile)),
            f"Vdd vdd 0 {VDD}", sweep.source("clk", "clk 0", ROOTS, 500),
            *cells, *wire]
    saved = ["clk", *taps.values(), *(pin for pin, leaf in pins.values())]
    for start in range(0, len(saved), 20):
        body.append(".save "+" ".join(f"v({p})" for p in saved[start:start+20]))
    body += [".control", "set num_threads=1"]
    if split:
        offsets = ladder_split(cells)
        stats["split"] = dict(mv_per_spine=[25, 25, -25, -25], fets=len(offsets))
        for key, value in offsets.items():
            body += [f"alter {key} = {value}", f"print {key}"]
    body += [f"tran {STEP}p {STOP}p 0 {STEP}p", "write trace.raw all", "quit", ".endc", ".end", ""]
    return "\n".join(body), taps, pins, stats


def directory(path, boost=False, tap_budget=48, layout=False, double=False, stretch=False, split=False,
              taper=False, drive=False, front=.8, pin_metal=False, stretch_tx=False, pairs=2, profile=()):
    suffix = ""
    if boost:
        suffix = "_boost" if tap_budget == 48 else f"_boost{tap_budget}"
    if layout:
        suffix += "_layout"
    if taper:
        suffix += "_taper" if front == .8 else "_taper70"
        if pairs != 2:
            suffix += f"p{pairs}"
    if drive:
        suffix += "_drive"
    if profile:
        suffix += "_profile"+"-".join(map(str, profile))
    if double:
        suffix += "_double"
    if stretch:
        suffix += "_stretch"
    if stretch_tx:
        suffix += "_tx"
    if split:
        suffix += "_split"
    if pin_metal:
        suffix += "_metal"
    return BUILD/(path.name+suffix)


def run(path, **options):
    dest = directory(path, **options)
    source, _, _, _ = deck(path, **options)
    sweep.fetch_models()
    stage(dest, "tt")
    for name, body in libraries(options.get("layout"), options.get("drive"), options.get("profile", ())).items():
        (dest/name).write_text(body)
    (dest/"run.sp").write_text(source)
    (dest/"trace.raw").unlink(missing_ok=True)
    subprocess.run(["ngspice", "-b", "-n", "run.sp", "-o", "run.log"], cwd=dest,
                   check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"})


def valid(record):
    rise, fall = record["rise_ps"], record["fall_ps"]
    return (len(rise) == len(fall) == len(record["peak_v"]) == len(ROOTS)
            and all(isfinite(v) for v in (*rise, *fall, *record["peak_v"]))
            and min(record["peak_v"]) >= .9*VDD
            and all(root < t0 < t1 for root, t0, t1 in zip(ROOTS, rise, fall))
            and all(t0 < t1 for t0, t1 in zip(fall, rise[1:])))


def span(values):
    return [round(min(values), 3), round(max(values), 3)] if values else []


def describe(names, traces):
    """Compute skew within each launch before taking the worst launch."""
    good = [name for name in names if valid(traces[name])]
    arrivals = [[traces[name]["rise_ps"][i]-root for name in good]
                for i, root in enumerate(ROOTS)]
    return dict(pins=len(names), bad=len(names)-len(good),
                delay_ps=span([x for row in arrivals for x in row]),
                max_skew_ps=round(max(max(a)-min(a) for a in arrivals), 3) if good else None,
                width_ps=span([w for name in good for w in widths(traces[name])]))


def data_edges(graph):
    """Map each data connection to its source and sink timing pins.

    A transmitter can drive multiple rail pairs from one launch. Use its
    first timing alias for every output of the same transmitter.
    """
    timing = {pin.split(":")[0]: alias for alias, (_, pin) in graph["branches"].items()
              if re.fullmatch(r"f\d+", alias)}
    sources = {}
    for name, (_, conn) in graph["cells"].items():
        if "launch" in conn:
            for net in conn.values():
                if re.fullmatch(r"t\d+", net):
                    sources[net] = timing[name]
        elif "fast" in conn:
            sources[conn["yt"]] = timing[name]
    for name, (_, conn) in graph["cells"].items():
        if "fast" in conn:
            for port in ("at", "bt", "ct"):
                if port in conn:
                    yield sources[conn[port]], timing[name]


def recovery(time, volts, nodes):
    """Find the shortest low interval at 10% of supply between two launches."""
    intervals, failed = [], []
    for name, node in nodes.items():
        low = edges(time, volts[node], .1*VDD)
        if len(low["rise_ps"]) == len(low["fall_ps"]) == 2:
            intervals.append((round(low["rise_ps"][1]-low["fall_ps"][0], 3), name))
        else:
            failed.append(name)
    return dict(min_low_ps=min(intervals) if intervals else None, bad_low=failed)


def slopes(time, voltage):
    """Keep both crossing lists even when a pulse fails to reach 80%."""
    low, high = (edges(time, voltage, ratio*VDD) for ratio in (.2, .8))
    return dict(rise20_ps=low["rise_ps"], rise80_ps=high["rise_ps"],
                fall80_ps=high["fall_ps"], fall20_ps=low["fall_ps"])


def analyze(path, **options):
    source, taps, pins, stats = deck(path, **options)
    dest = directory(path, **options)
    includes = libraries(options.get("layout"), options.get("drive"), options.get("profile", ()))
    if (dest/"run.sp").read_text() != source:
        raise ValueError("stale timing deck")
    for name, body in includes.items():
        if (dest/name).read_text() != body:
            raise ValueError(f"changed cell model {name}")
    log = (dest/"run.log").read_text().lower()
    if any(message in log for message in ("error", "warning", "aborted")):
        raise RuntimeError(f"check {dest}/run.log")
    if options.get("split"):
        expected = ladder_split(source.splitlines())
        shifts = re.findall(r"(@\S+\[delvto\])\s*=\s*(\S+)", log)
        if len(shifts) != len(expected) or {k: float(v) for k, v in shifts} != expected:
            raise ValueError("ladder threshold overrides disagree with the measurements")
    time, volts = read_raw(dest/"trace.raw", STOP)
    if edges(time, volts["clk"], VDD/2)["rise_ps"] != ROOTS:
        raise ValueError("port clock mismatch")
    traces = {name: edges(time, volts[pins[name][0]], VDD/2)
              for name in sorted(pins, key=lambda s: int(s[1:]))}
    markers = {tap: edges(time, volts[pin], VDD/2) for tap, pin in taps.items()}
    if any(max(v[0], v[-1]) > .1*VDD for v in volts.values()):
        raise ValueError("transient did not start and end quiescent")
    by_level, by_tree = defaultdict(list), defaultdict(list)
    for name, (_, leaf) in pins.items():
        kernel, level, _ = map(int, re.fullmatch(r"p(\d+)_(\d+)_l(\d+)", leaf).groups())
        by_level[level].append(name)
        by_tree[f"b{kernel}_{level}"].append(name)
    levels = []
    for j in sorted(by_level):
        summary = describe(by_level[j], traces)
        groups = [describe(by_tree[f"b{k}_{j}"], traces) for k in range(4)]
        summary["tree_skew_ps"] = [g["max_skew_ps"] for g in groups]
        levels.append(summary)
    graph = json.loads((path/"graph.json").read_text())
    hops = []
    for src, tgt in data_edges(graph):
        if valid(traces[src]) and valid(traces[tgt]):
            for j in range(len(ROOTS)):
                hop = traces[tgt]["rise_ps"][j]-traces[src]["rise_ps"][j]
                hops.append((round(hop, 3), src, tgt, j))
    files = {p.name: sha256(p.read_bytes()).hexdigest()
             for p in (path/"graph.json", path/"routed.spef", dest/"run.sp", dest/"and.spice",
                       *(dest/name for name in includes), dest/"models.spice")}
    result = dict(graph="tile", route=dest.name, corner="tt", temperature_c=25, supply_v=VDD,
                  roots_ps=ROOTS, period_ps=ROOTS[1]-ROOTS[0], step_ps=STEP, stop_ps=STOP,
                  fast_ff=PAD_FF, launch_ff=2*PAD_FF, wn=graph.get("wn", .8),
                  ngspice=re.search(r"(ngspice-\S+) done", log)[1],
                  sha256=files, route_stats=stats, levels=levels,
                  bad_pins=[n for n, row in traces.items() if not valid(row)],
                  bad_taps=[n for n, row in markers.items() if not valid(row)],
                  min_hop=min(hops) if hops else None, max_hop=max(hops) if hops else None,
                  negative_hops=sum(h[0] < 0 for h in hops), checked_hops=len(hops),
                  taps=markers, edges=traces)
    if graph.get("topology"):
        result["topology"] = graph["topology"]
        # The TX4 and first product gate use per-pin slew in the launch test.
        result["input_edges"] = {name: slopes(time, volts[pins[name][0]])
                                 for level in (0, 1) for name in by_level[level]}
    if any(options.get(k) for k in ("stretch", "drive", "stretch_tx", "pin_metal")):
        nodes = {name: node for name, (node, _) in pins.items()}
        result["recovery"] = recovery(time, volts, nodes | taps)
    (dest/"results.json").write_text(json.dumps(result, separators=(",", ":"), allow_nan=False)+"\n")
    print(f"{path.name} failed pins {len(result['bad_pins'])}, failed taps {len(result['bad_taps'])}")
    print("Last bank", levels[-1], "minimum, maximum hop", result["min_hop"], result["max_hop"])
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("route", help="tile build directory under build/surfing/wires")
    parser.add_argument("--read", action="store_true", help="reuse a matching saved transient")
    parser.add_argument("--boost", action="store_true", help="parallel drivers on heavy nets")
    parser.add_argument("--layout", action="store_true", help="use extracted timing cells")
    parser.add_argument("--double-spine", dest="double", action="store_true", help="parallel ladder inverters from stage two")
    parser.add_argument("--taper", action="store_true", help="slow the first two pairs to widen launch")
    parser.add_argument("--front", type=float, choices=[.7, .8], default=.8,
                        help="NMOS width of the launch pairs with --taper in µm")
    parser.add_argument("--pairs", type=int, default=2, help="number of launch pairs with --taper")
    parser.add_argument("--drive", action="store_true", help="use 1.3 µm inverters after the launch pairs")
    parser.add_argument("--profile", type=int, nargs="+", choices=SIZES, default=(),
                        help="pair widths in units of 10 nm, repeating the last width")
    parser.add_argument("--pin-metal", action="store_true", help="ground incident timing-pin metal loads")
    parser.add_argument("--stretch", action="store_true", help="delay the logic assist falling edge")
    parser.add_argument("--stretch-tx", action="store_true", help="delay the TX launch falling edge")
    parser.add_argument("--split", action="store_true", help="shift the two tile rows by ±25 mV")
    parser.add_argument("--tap-budget", type=int, choices=[48, 64, 65], default=48,
                        help="logic tap load per copy in fF with --boost")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.route):
        parser.error("invalid build directory")
    if args.tap_budget != 48 and not args.boost:
        parser.error("--tap-budget requires --boost")
    if args.front != .8 and not args.taper:
        parser.error("--front requires --taper")
    if args.pairs != 2 and not args.taper:
        parser.error("--pairs requires --taper")
    if args.profile and (args.taper or args.drive):
        parser.error("--profile replaces --taper and --drive")
    route = WIRES/args.route
    options = {k: v for k, v in vars(args).items() if k not in ("route", "read")}
    if not args.read:
        run(route, **options)
    analyze(route, **options)
