"""Route the signal connections of a dual-rail deck as black-box physical cells."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build/surfing/wires"
sys.path.insert(0, str(ROOT))

# Widths in sites of 0.46 µm. Pins follow the .subckt declaration order.
PINS = {
    "sxor": "at af bt bf fast yt yf",
    "sand": "at af bt bf fast yt yf",
    "smaj": "at af bt bf ct cf fast yt yf",
    "sxor3": "at af bt bf ct cf fast yt yf",
    "sbuf": "at af fast yt yf",
    "surf_tx": "d launch one zero",
    "surf_tx2": "d launch t0 f0 t1 f1",
    "surf_tx4": "d launch t0 f0 t1 f1 t2 f2 t3 f3",
    "surf_rx": "one zero clear q",
    "surf_tap": "a b y",
    "inv": "in out",
}
WIDTHS = dict(sxor=28, sand=28, smaj=32, sbuf=24, surf_tx=12, surf_rx=12,
              surf_tap=8, inv=4, tree_inv=6)
WIDE = dict(sxor=36, sand=36, smaj=40, sbuf=32)
SUPPORT = ("surf_tap", "surf_tx", "surf_rx", "inv", "tree_inv")
ALTERNATE = {"sxor3", "surf_tx2", "surf_tx4"}
HEIGHT = 5.44
PITCH = 0.46
SITE = HEIGHT * PITCH


def direction(kind, pin):
    output = (pin in ("yt", "yf", "q", "out", "y")
              or kind in ("surf_tx2", "surf_tx4") and pin not in ("d", "launch")
              or kind in ("surf_tx", "surf_tx_drive") and pin in ("one", "zero"))
    return "output" if output else "input"


def widen(graph, gains, tx_drive=(), data_drive=None):
    """Assign one strapped master to the driver of each requested tree net."""
    if (not isinstance(gains, dict) or not (gains or tx_drive or data_drive)
            or "boost" in graph or "physical_kinds" in graph):
        raise ValueError("expected fresh nonempty driver gains")
    physical = {inst: cell[0] for inst, cell in graph["cells"].items()}
    for net, n in gains.items():
        if type(n) is not int or n not in (2, 3) or net not in graph["nets"]:
            raise ValueError(f"expected a physical double or triple driver for {net}")
        driver, = (p for p, d in graph["nets"][net].items() if d == "output")
        inst = driver.partition(":")[0]
        base = physical.get(inst)
        if base not in ("surf_tap", "tree_inv"):
            raise ValueError(f"{net} is not a pulse shaper or a tree inverter output")
        master = f"{base}_{n}x"
        physical[inst] = master
        graph["widths"][master] = n * graph["widths"][base]
    if tx_drive:
        for inst in tx_drive:
            if physical.get(inst) != "surf_tx":
                raise ValueError(f"expected a single-pair transmitter at {inst}")
            physical[inst] = "surf_tx_drive"
        graph["tx_drive"] = sorted(tx_drive)
    if data_drive:
        for inst, tier in data_drive.items():
            base = physical.get(inst)
            if base not in WIDE or type(tier) is not int or tier not in (2, 3, 4):
                raise ValueError(f"invalid data drive {tier} for {inst}")
            physical[inst] = f"{base}_x{tier}"
        graph["data_drive"] = data_drive
    graph["physical_kinds"] = physical
    if gains:
        graph["boost"] = gains


def stretch(deck, names):
    """Delay selected stop signals through two physical inverters each."""
    remaining = set(names)
    if len(remaining) != len(names):
        raise ValueError("duplicate pulse shaper")
    result = []
    for line in deck.splitlines():
        parts = line.split()
        if parts and parts[0].lower() in remaining:
            name = parts[0].lower()
            if not re.fullmatch(r"xb\d+_\d+", name) or parts[5] != "surf_tap":
                raise ValueError(f"invalid pulse shaper {name}")
            mid, end = f"{name}_mid", f"{name}_end"
            result.extend([f"Xdelay1_{name} {parts[2]} {mid} vdd inv wn=0.7",
                           f"Xdelay2_{name} {mid} {end} vdd inv wn=0.7"])
            parts[2] = end
            line = " ".join(parts)
            remaining.remove(name)
        result.append(line)
    if remaining:
        raise ValueError(f"unknown pulse shapers {sorted(remaining)}")
    return "\n".join(result) + "\n"


def driver_gains(raw, source_hashes):
    """Read a direct gain map or a pulse simulation tied to the same SPEF."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("expected a gain map or pulse report")
    if "route_stats" not in data:
        return data
    for key in ("graph.json", "routed.spef"):
        if data.get("sha256", {}).get(key) != source_hashes[key]:
            raise ValueError(f"driver sizing used a different {key}")
    if "boost" not in data["route_stats"]:
        raise ValueError("pulse report has no driver sizing")
    if {"double_spine", "stretch", "stretch_tx"} & data["route_stats"].keys():
        raise ValueError("a driver-only repair cannot reproduce a modified pulse chain")
    return data["route_stats"]["boost"]["gains"]


def pin_order(interfaces=None):
    """Extend the standard SPICE pin orders with additional masters."""
    if not interfaces:
        return PINS
    for kind, order in interfaces.items():
        if kind in PINS and PINS[kind] != order:
            raise ValueError(f"changed standard pin order for {kind}")
        if not order or len(set(order.split())) != len(order.split()):
            raise ValueError(f"invalid pin order for {kind}")
    return {**PINS, **interfaces}


def connectivity(deck, *, interfaces=None):
    """Treat each explicit pi-section resistor as a wire between named ports."""
    orders = pin_order(interfaces)
    aliases = {}
    cells = {}
    widths = dict(WIDTHS)
    branches = {}
    lines = deck.lower().split(".control")[0].splitlines()
    for line in lines:
        if line.startswith("r"):
            ident, src, dst, _ = line.split()
            if dst in aliases or src in aliases or dst in aliases.values():
                raise ValueError(f"unexpected tree wire {line}")
            aliases[dst] = src
    nets = defaultdict(dict)
    for line in lines:
        if line.startswith("x"):
            parts = line.split()
            args = [arg for arg in parts if "=" not in arg]
            name, *nodes, power, kind = args
            if kind not in orders or power != "vdd":
                raise ValueError(f"unknown cell {line}")
            pins = orders[kind].split()
            if kind == "inv" and name.startswith("xp"):
                kind = "tree_inv"
        elif line.startswith("cpad"):
            name, node, ground, cap = line.split()
            if ground != "0" or not cap.endswith("f"):
                raise ValueError(f"unexpected padding capacitor {line}")
            sites = math.ceil(float(cap[:-1]) * 0.598624484 / SITE)
            kind = f"pad{sites}"
            widths[kind] = sites
            nodes, pins = [node], ["a"]
        else:
            continue
        if name in cells:
            raise ValueError(f"duplicate cell {name}")
        conn = {}
        for pin, node in zip(pins, nodes, strict=True):
            wire = aliases.get(node, node)
            key = f"{name}:{pin}"
            if node in aliases:
                if node in branches:
                    raise ValueError(f"ambiguous destination {node}")
                branches[node] = [wire, key]
            conn[pin] = wire
            nets[wire][key] = direction(kind, pin)
        cells[name] = [kind, conn]
    if branches.keys() != aliases.keys():
        raise ValueError("unconnected distribution outputs")
    ports = {}
    for net, pins in nets.items():
        if re.fullmatch(r"d\d+|clk|clear", net):
            ports[net] = "input"
            pins[net] = "output"
        if re.fullmatch(r"q\d+", net):
            ports[net] = "output"
            pins[net] = "input"
        if list(pins.values()).count("output") != 1:
            raise ValueError(f"net {net} needs one driver")
    return dict(cells=cells, widths=widths, ports=ports, nets=dict(nets), branches=branches)


def proxy(kind, pins, sites):
    """Keep M1 for internal wiring and assign distinct M2 access tracks."""
    width = sites * PITCH
    lef = [f"MACRO {kind}", " CLASS CORE ;", " ORIGIN 0 0 ;",
           f" SIZE {width:.3f} BY {HEIGHT} ;", " SYMMETRY X Y ;", " SITE unithddbl ;"]
    for idx, pin in enumerate(pins):
        track = int((idx + 0.5)*sites/len(pins))
        x = (track + 0.5) * PITCH
        lef.extend([f" PIN {pin}", f"  DIRECTION {direction(kind, pin).upper()} ;",
                    "  USE SIGNAL ;", "  PORT", "   LAYER met2 ;",
                    f"   RECT {x-.14:.3f} 2.25 {x+.14:.3f} 3.19 ;", "  END", f" END {pin}"])
    for pin, use, y in [("vss", "GROUND", 0), ("vdd", "POWER", HEIGHT)]:
        lef.extend([f" PIN {pin}", "  DIRECTION INOUT ;", f"  USE {use} ;", "  PORT",
                    "   LAYER met1 ;", f"   RECT 0 {y-.17:.3f} {width:.3f} {y+.17:.3f} ;",
                    "  END", f" END {pin}"])
    lef.extend([" OBS", "  LAYER met1 ;", f"  RECT 0 0.42 {width:.3f} 5.02 ;", " END",
                f"END {kind}"])
    return "\n".join(lef)


def macro_text(text, kind):
    match = re.search(rf"^MACRO {kind}\s.*?^END {kind}$", text, re.S | re.M)
    if not match:
        raise ValueError(f"missing LEF macro {kind}")
    return match.group()


def read_macros(text, widths, names, *, interfaces=None):
    """Check the width grid and the LEF pins against the netlist interface."""
    orders = pin_order(interfaces)
    result = {}
    for kind in names:
        macro = macro_text(text, kind)
        pins = set(re.findall(r"^\s+PIN (\w+)", macro, re.M))
        base = re.sub(r"_(?:[23]x|x[234])$", "", kind)
        base = re.sub(r"^(inv|surf_tap)_\d{3}$", r"\1", base)
        if kind == "surf_tx_drive":
            base = "surf_tx"
        required = orders["inv" if base == "tree_inv" else base].split()
        if pins != set(required) | {"vss", "vdd"}:
            raise ValueError(f"unexpected LEF pins on {kind}")
        for pin in required:
            if not re.search(rf"PIN {pin}\s+DIRECTION {direction(kind,pin).upper()} ;", macro):
                raise ValueError(f"direction mismatch on {kind}/{pin}")
        w, h = map(float, re.search(r"SIZE ([\d.]+) BY ([\d.]+)", macro).groups())
        if h != HEIGHT or not math.isclose(w/PITCH, round(w/PITCH)):
            raise ValueError(f"off-grid cell {kind}")
        widths[kind] = round(w/PITCH)
        result[kind] = macro
    return result


def write_inputs(path, graph, utilization, layout=None, support=None, straps=None,
                 alternate=None, data=None, *, support_names=SUPPORT, generated=None):
    cells, nets = graph["cells"], graph["nets"]
    widths, ports = graph["widths"], graph["ports"]
    physical = graph.get("physical_kinds", {})
    kinds = {physical.get(name, kind): list(conn) for name, (kind, conn) in cells.items()}
    macros = {}
    boosted = [kind for kind in kinds if kind.endswith(("_2x", "_3x"))]
    # The compiler explicitly requests its transmitter masters from Narrow.
    # Preserve those shapes when arithmetic cells also use the alternate LEF.
    support_names = tuple(support_names)
    special = sorted((kinds.keys() & ALTERNATE) - (set(support_names) if support else set()))
    if special and not alternate and generated is None:
        alternate = HERE.parent / "layout/alternate.lef"
    tx = HERE.parent / "drive/tx.lef" if "surf_tx_drive" in kinds else None
    sized = [kind for kind in kinds if re.search(r"_x[234]$", kind)]
    for file, label, names in ((layout, "layout", WIDE),
                               (support, "support", support_names),
                               (alternate, "alternate", special),
                               (tx, "tx", ("surf_tx_drive",)),
                               (data, "data", sized),
                               (straps, "straps", boosted)):
        if file:
            snapshot = path / (label + ".lef")
            shutil.copyfile(file, snapshot)
            raw = snapshot.read_bytes()
            macros.update(read_macros(raw.decode(), widths, names))
            graph[label + "_sha256"] = sha256(raw).hexdigest()
    if generated is not None:
        # A compiled mixed library must supply a drawn macro for every master.
        if macros or generated.keys() != kinds.keys():
            raise ValueError("expected exactly the active generated masters")
        macros = generated
    lib = ['library (wires) {', 'delay_model : table_lookup;', 'time_unit : "1ns";',
           'capacitive_load_unit (1,pf);', 'voltage_unit : "1V";', 'current_unit : "1mA";']
    lef = ["VERSION 5.7 ;", 'BUSBITCHARS "[]" ;', 'DIVIDERCHAR "/" ;']
    for edge in ("rise", "fall"):
        for prop, pct in (("input", 50), ("output", 50), ("slew_lower", 20), ("slew_upper", 80)):
            lib.append(f"{prop}_threshold_pct_{edge} : {pct};")
    for kind, pins in sorted(kinds.items()):
        sites = widths[kind]
        lib.append(f"cell ({kind}) {{ area : {sites*SITE:.6f};")
        for pin in pins:
            lib.append(f" pin ({pin}) {{ direction : {direction(kind,pin)}; }}")
        lib.append("}")
        lef.append(macros.get(kind) or proxy(kind, pins, sites))
    lib.append("}")
    lef.append("END LIBRARY")
    (path / "cells.lef").write_text("\n".join(lef)+"\n")
    (path / "logic.lib").write_text("\n".join(lib)+"\n")
    v = ["module wave_tile("+", ".join(sorted(ports))+");"]
    v.extend(f"{direction} {net};" for net, direction in sorted(ports.items()))
    v.extend(f"wire {net};" for net in sorted(nets.keys()-ports.keys()))
    for name, (kind, conn) in cells.items():
        args = ", ".join(f".{pin}({node})" for pin, node in conn.items())
        v.append(f"{physical.get(name, kind)} {name} ({args});")
    (path / "graph.v").write_text("\n".join(v)+"\nendmodule\n")
    counts = Counter(physical.get(name, cell[0]) for name, cell in cells.items())
    area = sum(widths[k]*count*SITE for k,count in counts.items())
    edge = graph.get("core_um", math.ceil(math.sqrt(area/utilization)/HEIGHT)*HEIGHT)
    die = edge+20
    (path / "floorplan.tcl").write_text(
        f"set density {min(utilization+.13,.90):.3f}\n"
        f"initialize_floorplan -site unithddbl -die_area {{0 0 {die:.3f} {die:.3f}}} "
        f"-core_area {{10 10 {edge+10:.3f} {edge+10:.3f}}}\n")
    graph.update(counts=counts, cell_area_um2=round(area,4), core_um=round(edge,3),
                 target_utilization=utilization)
    (path / "graph.json").write_text(json.dumps(graph, sort_keys=True)+"\n")


def check_source(source, require_route=False):
    manifest = source / "results.json"
    if not require_route and (source / "placement.json").is_file():
        manifest = source / "placement.json"
    report = json.loads(manifest.read_text())
    tracked = {"placed.def", "graph.json", "cells.lef", "floorplan.tcl"}
    if require_route:
        tracked.add("routed.spef")
    optional = {"layout.lef", "support.lef", "alternate.lef", "source.spice",
                "straps.lef", "tx.lef", "gains.json", "rc.json"}
    tracked.update(optional & report["sha256"].keys())
    for filename in tracked:
        if sha256((source / filename).read_bytes()).hexdigest() != report["sha256"][filename]:
            raise ValueError(f"changed source {filename}")
    return report


def boosted_inputs(path, source, gain_file, straps, resize_tx=False, layout=None, support=None,
                   data=None, all_tx=False, stretch_group=None):
    """Fit updated masters on the same rows, retaining the deck and port locations."""
    from surfing.grouping.place import widen_tcl
    report = check_source(source, require_route=True)
    graph = json.loads((source / "graph.json").read_text())
    if "physical_kinds" in graph and not data:
        raise ValueError("retain existing masters and use --data-lef to resize a boosted seed")
    if graph.get("data_drive") or graph.get("stretch_taps"):
        raise ValueError("start data resizing from an unmodified data path")
    if (source / "source.spice").is_file():
        deck = (source / "source.spice").read_bytes()
    else:
        from surfing.tile.run import design
        deck = design(graph["design"], by_output=graph["by_output"], wn=graph["wn"])["deck"].encode()
    if sha256(deck).hexdigest() != graph["deck_sha256"]:
        raise ValueError("source deck changed")
    # Sorted JSON puts "af" before "at". Restore the source pin order so
    # widening a clock driver cannot swap the synthetic data pin locations.
    ordered = connectivity(deck.decode())
    for key in ("cells", "nets", "branches", "ports"):
        if graph[key] != ordered[key]:
            raise ValueError(f"source deck and placed {key} differ")
        graph[key] = ordered[key]
    tx_drive = graph.pop("tx_drive", [])
    gains = graph.pop("boost", {})
    existing = graph.pop("physical_kinds", None)
    if existing:
        original = dict(cells=graph["cells"], nets=graph["nets"], widths=graph["widths"].copy())
        widen(original, gains, tx_drive)
        if existing != original["physical_kinds"] or gain_file or straps or resize_tx:
            raise ValueError("inconsistent prior driver plan")
        if "straps_sha256" in graph:
            straps = source / "straps.lef"
    if gain_file:
        raw = gain_file.read_bytes()
        graph["sizing_sha256"] = sha256(raw).hexdigest()
        gains = driver_gains(raw, report["sha256"])
    if gains:
        (path / "gains.json").write_text(json.dumps(gains, sort_keys=True) + "\n")
    data_drive = {}
    if data:
        from surfing.drive.resize import assignments
        plan = assignments(graph, json.loads((source / "rc.json").read_text()))
        data_drive = {k: tier for k, (_, tier, _) in plan.items() if tier > 1}
        graph["data_rc_sha256"] = report["sha256"]["rc.json"]
    if stretch_group:
        names = sorted(name for name, (kind, _) in graph["cells"].items()
                       if kind == "surf_tap" and (stretch_group == "all"
                       or name.endswith("_0") == (stretch_group == "tx")))
        graph["stretch_taps"] = names
        deck = stretch(deck.decode(), names).encode()
        graph["deck_sha256"] = sha256(deck).hexdigest()
        new = connectivity(deck.decode())
        for key in ("cells", "nets", "branches", "ports"):
            graph[key] = new[key]
    (path / "source.spice").write_bytes(deck)
    if all_tx:
        tx_drive = sorted(k for k, (kind, _) in graph["cells"].items() if kind == "surf_tx")
        if not tx_drive:
            raise ValueError("--all-tx requires single-pair transmitters")
    if resize_tx:
        from surfing.drive.tx import select
        plan = select(source)
        (path / "tx_plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        tx_drive = sorted(plan["tx_drive_ff"])
    if gain_file or gains or tx_drive or data_drive:
        widen(graph, gains, tx_drive, data_drive)
    graph["refit_from_sha256"] = report["sha256"]["placed.def"]
    replaced = set(WIDE if layout else ()) | set(SUPPORT if support else ())
    if not layout and "layout_sha256" in graph:
        layout = source / "layout.lef"
    if not support and "support_sha256" in graph:
        support = source / "support.lef"
    alternate = source / "alternate.lef" if "alternate_sha256" in graph else None
    write_inputs(path, graph, graph["target_utilization"], layout, support, straps, alternate, data)
    original = (source / "cells.lef").read_text()
    target = (path / "cells.lef").read_text()
    for kind in (report["counts"].keys() & graph["counts"].keys()) - replaced:
        if macro_text(original, kind) != macro_text(target, kind):
            raise ValueError(f"widening changed the abstract for {kind}")
    if (path / "floorplan.tcl").read_bytes() != (source / "floorplan.tcl").read_bytes():
        raise ValueError("boosting changed the floorplan")
    (path / "placement.tcl").write_text(widen_tcl(source, path))
    return graph


def spine_positions(graph):
    """Pin one timing chain in each quadrant, starting near the shared input."""
    edge = graph["core_um"]
    midx = round((10+edge/2)/PITCH)
    midy = round((10+edge/2)/HEIGHT)
    lines = ["set block [ord::get_db_block]"]
    taps = sum(kind == "surf_tap" for kind, _ in graph["cells"].values()) // 4
    for bank in range(4):
        sy = -1 if bank < 2 else 1
        sx = 1 if bank % 2 else -1
        # Two more inverter pairs terminate the last shapers.
        for level in range(taps + 2):
            row = midy + sy*(level+3)
            # Rows start at 10.88 um. Flip both supply rails and placement
            # direction so all four chains have identical pin-to-pin spans.
            flipped = (row - 2) % 2
            orient = ("R0", "MX")[flipped] if sx == 1 else ("MY", "R180")[flipped]
            site = midx + sx*(24 + 12*level)
            for name in (f"neg{level}", f"clk{level+1}", str(level)):
                inst = f"xb{bank}_{name}"
                if inst not in graph["cells"]:
                    if level >= taps and name == str(level):
                        continue
                    raise ValueError(f"missing backbone cell {inst}")
                master = graph.get("physical_kinds", {}).get(inst, graph["cells"][inst][0])
                width = graph["widths"][master]
                left = site if sx == 1 else site - width
                lines.extend([f"set gate [$block findInst {inst}]",
                              f"$gate setOrient {orient}",
                              f"$gate setLocation {left*460} {row*5440}",
                              "$gate setPlacementStatus FIRM"])
                site += sx*width
    return "\n".join(lines)+"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", choices=["dot4", "tile"])
    parser.add_argument("--topology", choices=["staggered", "fanout", "fused"],
                        help="select an alternative arithmetic graph")
    stop = parser.add_mutually_exclusive_group()
    stop.add_argument("--inputs-only", action="store_true",
                      help="generate floorplan inputs without starting OpenROAD")
    stop.add_argument("--place-only", action="store_true",
                      help="save a legal placement for --regroup without routing")
    parser.add_argument("--name", required=True)
    parser.add_argument("--utilization", type=float)
    parser.add_argument("--routing-reserve", type=float,
                        help="fraction of tracks held back from global routing")
    parser.add_argument("--by-output", action="store_true")
    parser.add_argument("--wn", type=float)
    parser.add_argument("--wide", action="store_true")
    parser.add_argument("--lef", type=Path)
    parser.add_argument("--support", type=Path)
    parser.add_argument("--via-in-pin", action="store_true",
                        help="force met2 to met3 vias entirely inside the met2 pin")
    parser.add_argument("--spines", action="store_true")
    parser.add_argument("--regroup", type=Path)
    parser.add_argument("--localize", action="store_true")
    parser.add_argument("--pair-taps", action="store_true")
    parser.add_argument("--shorten", action="store_true",
                        help="penalize long transmitter and early data nets")
    parser.add_argument("--placement-from", "--boost-from", type=Path,
                        help="fit new masters on a previously routed placement")
    parser.add_argument("--gains", type=Path, help="driver multiplicities or a tree --boost JSON report")
    parser.add_argument("--straps", type=Path, help="optional LEF for strapped drivers")
    tx = parser.add_mutually_exclusive_group()
    tx.add_argument("--resize-tx", action="store_true", help="size TX using the original RC")
    tx.add_argument("--all-tx", action="store_true", help="use stronger single-pair transmitters")
    parser.add_argument("--data-lef", type=Path, help="resize data gates using the seed's wire loads")
    parser.add_argument("--stretch", choices=["tx", "logic", "all"],
                        help="add an inverter pair to each selected shaper's stop input")
    args = parser.parse_args()
    if (not re.fullmatch("[A-Za-z0-9_-]+", args.name)
            or args.utilization is not None and not 0.2 <= args.utilization <= .75):
        parser.error("invalid build name or utilization")
    if args.wn is not None and (not math.isfinite(args.wn) or args.wn <= 0):
        parser.error("inverter width must be positive")
    if args.routing_reserve is not None and not 0 <= args.routing_reserve < 1:
        parser.error("expected a track reserve in [0,1)")
    if args.straps and not args.gains:
        parser.error("--straps requires --gains")
    edits = args.gains or args.resize_tx or args.all_tx or args.data_lef or args.stretch
    if not args.placement_from and edits:
        parser.error("physical edits need a routed source placement")
    if args.placement_from:
        if not (edits or args.lef or args.support):
            parser.error("specify replacement LEFs or a driver resizing plan")
        if (args.spines or args.regroup or args.wide or args.by_output
                or args.via_in_pin or args.localize or args.pair_taps or args.shorten or args.design
                or args.topology or args.wn is not None or args.utilization is not None):
            parser.error("replacement masters inherit the source deck and placement")
        path = BUILD / args.name
        path.mkdir(parents=True, exist_ok=False)
        if (args.placement_from / "via_in_pin").exists():
            (path / "via_in_pin").touch()
        graph = boosted_inputs(path, args.placement_from, args.gains, args.straps,
                               args.resize_tx, args.lef, args.support, args.data_lef,
                               args.all_tx, args.stretch)
        return route(path, graph, args.inputs_only, args.place_only, args.routing_reserve)
    args.wn = args.wn or .8
    args.utilization = args.utilization or .55
    args.design = args.design or "tile"
    from surfing.tile.run import design
    if args.localize and not args.regroup:
        parser.error("local placement needs --regroup with a source placement")
    if (args.pair_taps or args.shorten) and not args.localize:
        parser.error("--pair-taps and --shorten require --localize")
    topology = None
    if args.topology:
        import optimized
        if args.topology == "staggered" and args.design == "tile" and args.by_output:
            parser.error("the staggered tile shares gates between dot products")
        topology = optimized.build(args.design, args.topology)
    deck = design(args.design, by_output=args.by_output, wn=args.wn, graph_obj=topology)["deck"]
    if args.regroup:
        from surfing.grouping.group import regroup, placement_tcl
        check_source(args.regroup)
        grouping = dict(localize=args.localize)
        if args.pair_taps:
            grouping["pair_taps"] = True
        if args.shorten:
            grouping["shorten"] = True
        deck = regroup(deck, args.regroup, **grouping)
    if args.spines and (args.regroup or args.design != "tile" or not args.by_output):
        parser.error("fixed spines need a new by-output tile")
    graph = connectivity(deck)
    graph.update(by_output=args.by_output, wn=args.wn, design=args.design)
    if args.topology:
        graph["topology"] = args.topology
    if args.regroup:
        graph.update(grouping)
        graph["source_placement_sha256"] = sha256((args.regroup / "placed.def").read_bytes()).hexdigest()
    if args.wide:
        graph["widths"].update(WIDE)
    path = BUILD / args.name
    path.mkdir(parents=True, exist_ok=False)
    if args.via_in_pin:
        (path / "via_in_pin").touch()
    graph["deck_sha256"] = sha256(deck.encode()).hexdigest()
    (path / "source.spice").write_text(deck)
    write_inputs(path, graph, args.utilization, args.lef, args.support)
    if args.spines:
        (path / "spines.tcl").write_text(spine_positions(graph))
    if args.regroup:
        if (path / "cells.lef").read_bytes() != (args.regroup / "cells.lef").read_bytes():
            raise ValueError("regrouping requires an identical cell library")
        if (path / "floorplan.tcl").read_bytes() != (args.regroup / "floorplan.tcl").read_bytes():
            raise ValueError("regrouping requires an identical floorplan")
        (path / "placement.tcl").write_text(placement_tcl(args.regroup, **grouping))
    route(path, graph, args.inputs_only, args.place_only, args.routing_reserve)


def route_script(iteration_reports=False):
    """Optionally keep each completed repair pass's DRC markers."""
    source = (HERE / "route.tcl").read_text()
    if iteration_reports:
        flag = "-output_drc drc.rpt"
        if source.count(flag) != 1:
            raise ValueError("unexpected detailed routing command")
        source = source.replace(flag, flag + " -drc_report_iter_step 1")
    return source


def route(path, graph, inputs_only=False, place_only=False, reserve=None, *, iteration_reports=False,
          custom_tcl=None):
    print(path, graph["cell_area_um2"], graph["counts"], flush=True)
    (path / "route.tcl").write_text(custom_tcl or route_script(iteration_reports))
    shutil.copyfile(HERE / "clearance.py", path / "clearance.py")
    if reserve is not None:
        (path / "routing_reserve").write_text(f"{reserve}\n")
    if inputs_only:
        return
    if place_only:
        (path / "place_only").touch()
    library = Path(os.environ["SKY130HD"]).resolve(strict=True)
    platform = [library / name for name in (
        "sky130hd.tlef", "sky130hd.vars", "sky130hd.tracks", "sky130hd.rcx_rules")]
    inputs = [*platform, *sorted(f for f in path.iterdir() if f.is_file())]
    hashes = {f.name: sha256(f.read_bytes()).hexdigest() for f in inputs}
    (path / "inputs.json").write_text(json.dumps(hashes, indent=2)+"\n")
    command = ["flock", str(ROOT / "build/route.lock"), os.getenv("OPENROAD","openroad"),
               "-no_init", "-exit", "-threads", "2", "route.tcl"]
    with (path / "openroad.log").open("w") as log:
        result = subprocess.run(command, cwd=path, stdout=log, stderr=subprocess.STDOUT,
                                env={**os.environ, "SKY130HD": str(library), "OMP_NUM_THREADS": "2",
                                     "WIRE_PYTHON": sys.executable})
    if result.returncode:
        raise SystemExit((path / "openroad.log").read_text()[-1100:])
    if hashes != {f.name: sha256(f.read_bytes()).hexdigest() for f in inputs}:
        raise ValueError("physical inputs changed while routing")
    if place_only:
        log = (path / "openroad.log").read_text()
        if "PLACEMENT checked=1" not in log or "[ERROR" in log:
            raise ValueError("missing successful placement check")
        outputs = ["placed.def", "clearance.json", "openroad.log", "inputs.json"]
        hashes.update({f: sha256((path/f).read_bytes()).hexdigest() for f in outputs})
        info = dict(routed=False, sha256=hashes, cell_area_um2=graph["cell_area_um2"])
        (path / "placement.json").write_text(json.dumps(info, indent=2)+"\n")
        return
    from report import summarize
    print(summarize(path)["statistics"]["data"])


if __name__ == "__main__":
    main()
