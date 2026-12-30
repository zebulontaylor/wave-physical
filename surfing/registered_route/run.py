"""Attach the powered HD interface to an automatically generated dot product."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from surfing.compact.design import circuit
from surfing.readout import routed
from surfing.wires import build, report

BUILD = ROOT / "build/surfing/registered_route"
SOURCE = ROOT / "build/surfing/compact_route/dot4_tight"
HD = "sky130_fd_sc_hd__"
PINS = {"dlxtn_1": ("D", "GATE_N", "Q"), "dfxtp_1": ("CLK", "D", "Q"),
        "clkinv_2": ("A", "Y"), "clkinv_4": ("A", "Y"),
        "bufinv_16": ("A", "Y"), "clkbuf_4": ("A", "X")}


def capture_loads():
    """One inverting load for each of the six capture clocks per dot."""
    return {f"xk{k}_load{n}": ["clkinv_2", {"A": f"k{k}_cap{n//2}_{n%2}",
                                            "Y": f"k{k}_spare{n}"}]
            for k in range(4) for n in range(6)}


def boundary(tile=False, split=False, spares=False):
    """Extract devices directly from the waveform bench, excluding lumped parasitics."""
    if spares and not (tile and split):
        raise ValueError("capture loads require split tile clocks")
    if tile:
        from surfing.readout import reg_tile
        lines, _ = reg_tile.interface(split=split, spares=spares)
    else:
        words = circuit("cut2", 480, name="dot4")["source"]["words"]
        lines, _ = routed.interface(words, True, -174, tight=True)
    cells, devices = {}, []
    for line in lines:
        if not line.startswith("X"):
            continue
        name, *inputs, out, kind = line.split()
        name = name.lower()
        pins = PINS[kind]
        if name in cells or inputs[-4:] != ["0", "0", "vdd", "vdd"]:
            raise ValueError(f"invalid interface device {line}")
        if kind == "dlxtn_1" and not tile:
            # Every input nibble shares its clock with the corresponding
            # nibble on the other multiplicand, keeping those latches local.
            i = int(name.removeprefix("xl"))
            inputs[1] = f"lc{(i % 16)//4}"
            line = " ".join((line.split()[0], *inputs, out, kind))
        cells[name] = [kind, dict(zip(pins, [*inputs[:-4], out], strict=True))]
        devices.append(line)
    if spares and any(cells.get(k) != v for k, v in capture_loads().items()):
        raise ValueError("capture loads differ from the expected one inverter per clock leaf")
    return cells, devices


def graph_from(source, split=False, spares=False):
    placement_only = (source/"placement.json").is_file()
    if placement_only:
        from surfing.compact_route.repeat import footprint
        seed = build.check_source(source)
        if (seed["routed"] or (source/"results.json").exists() or (source/"routed.spef").exists()
                or not (source/"place_only").is_file()
                or footprint(source) != json.loads((source/"footprint.json").read_text())):
            raise ValueError("expected a checked placement template from repeat.py --place-only")
    else:
        build.check_source(source, require_route=True)
    g = json.loads((source / "graph.json").read_text())
    tile = g["design"] == "tile" and g["topology"] == "local_tx2"
    if g["profile"] not in {"tight", "folded"} or (not tile and g["design"] != "dot4"):
        raise ValueError("expected a tight or folded dot product or four local dots")
    if g["profile"] == "folded":
        if len(g["cells"]) != 387*(4 if tile else 1) or any(
                k.startswith("pad") for k in g["physical_kinds"].values()):
            raise ValueError("expected a pad-free folded layout")
        g["padfree"] = True
    if split:
        if not tile or g["profile"] != "folded":
            raise ValueError("split capture clocks require the folded tile")
        g["split"] = True
    interface, devices = boundary(tile, split, spares)
    if spares:
        g["spares"] = True
    if g["cells"].keys() & interface.keys():
        raise ValueError("boundary instance collides with core")
    def spine(instance):
        if not tile:
            return "spine"
        match = re.fullmatch(r"xb([0-3])_(?:neg)?0", instance.lower())
        if not match:
            raise ValueError(f"unexpected core clock load {instance}")
        return "spine"+match[1]

    for name, (kind, pins) in g["cells"].items():
        for pin in pins:
            if pins[pin] == "clk":
                pins[pin] = spine(name)
    g["cells"].update(interface)
    g["physical_kinds"].update({name: HD + kind for name, (kind, _) in interface.items()})
    ports = {"clk": "input", "clear": "input"}
    ports.update({f"ext{i}": "input" for i in range(64 if tile else 32)})
    ports.update({f"out{i}": "output" for i in range(40 if tile else 10)})
    nets = defaultdict(dict)
    for name, (kind, pins) in g["cells"].items():
        for pin, net in pins.items():
            if kind in PINS:
                direction = "output" if pin == PINS[kind][-1] else "input"
            else:
                direction = build.direction(kind, pin)
            nets[net][f"{name}:{pin}"] = direction
    for name, direction in ports.items():
        nets[name][name] = "output" if direction == "input" else "input"
    unloaded = {net for net, pins in g["nets"].items() if len(pins) == 1}
    if spares:
        for name, (_, pins) in capture_loads().items():
            if nets[pins["Y"]] != {name+":Y": "output"}:
                raise ValueError(f"extra sink on dummy output of {name}")
            unloaded.add(pins["Y"])
    for name, pins in nets.items():
        if list(pins.values()).count("output") != 1 or (len(pins) == 1) != (name in unloaded):
            raise ValueError(f"invalid drivers/loads on {name}: {pins}")
    core = (source / "source.spice").read_text().splitlines()
    lines = [re.sub(r"\bclk\b", lambda _: spine(s.split()[0]), s)
             for s in core if s.lower().startswith(("x", "cpad"))]
    deck = "\n".join(lines + devices) + "\n"
    if {s.split()[0].lower() for s in lines + devices} != g["cells"].keys():
        raise ValueError("source instance mismatch")
    g.update(design="tile_reg" if tile else "dot4_reg", ports=ports, nets=dict(nets), source_trial=source.name,
             source_placement_sha256=report.digest(source/"placed.def"),
             source_spef_sha256=None if placement_only else report.digest(source/"routed.spef"),
             deck_sha256=sha256(deck.encode()).hexdigest())
    if placement_only:
        g.update(source_stage="placement", source_manifest_sha256=report.digest(source/"placement.json"))
    return g, deck


def write_inputs(path, source, split=False, spares=False):
    g, deck = graph_from(source, split, spares)
    path.mkdir(parents=True)
    hd = Path(os.environ["SKY130HD"]) / "sky130hd_std_cell.lef"
    pdk = hd.read_text()
    lef = [(source / "cells.lef").read_text().rstrip().removesuffix("END LIBRARY")]
    lib = [(source / "logic.lib").read_text().rstrip().removesuffix("}")]
    for kind, pins in PINS.items():
        master = HD + kind
        macro = build.macro_text(pdk, master)
        w, h = map(float, re.search(r"SIZE\s+(\S+)\s+BY\s+(\S+)", macro).groups())
        sites = round(w / .46)
        if abs(w - sites*.46) > 1e-6 or h != 2.72 or "SITE unithd ;" not in macro:
            raise ValueError(f"unexpected site or dimensions for {master}")
        g["widths"][master] = sites
        if not set(pins) <= set(re.findall(r"\bPIN (\w+)", macro)):
            raise ValueError(f"missing HD pin on {master}")
        lef.append(re.sub(r"SIZE\s+(\S+)\s+BY\s+(\S+)", r"SIZE \1 BY \2", macro))
        lib.append(f"cell ({master}) {{ area : {w*h:.6f};")
        for pin in pins:
            direction = "output" if pin == pins[-1] else "input"
            lib.append(f" pin ({pin}) {{ direction : {direction}; }}")
        lib.append("}")
    (path / "cells.lef").write_text("\n".join(lef) + "\nEND LIBRARY\n")
    (path / "logic.lib").write_text("\n".join(lib) + "\n}\n")
    (path / "source.spice").write_text(deck)
    v = ["module wave_tile(" + ", ".join(sorted(g["ports"])) + ");"]
    v.extend(f"{d} {net};" for net, d in sorted(g["ports"].items()))
    v.extend(f"wire {n};" for n in sorted(g["nets"].keys()-g["ports"].keys()))
    counts = Counter()
    for name, (kind, conn) in g["cells"].items():
        master = g["physical_kinds"].get(name, kind)
        counts[master] += 1
        args = ", ".join(f".{p}({n})" for p, n in conn.items())
        v.append(f"{master} {name} ({args});")
    (path / "graph.v").write_text("\n".join(v)+"\nendmodule\n")
    boundary_area = sum(g["widths"][master]*n*.46*2.72 for master, n in counts.items()
                        if master.startswith(HD))
    g.update(hd_lef_sha256=report.digest(hd), boundary_area_um2=round(boundary_area,4),
             core_cell_area_um2=g["cell_area_um2"], counts=counts,
             cell_area_um2=round(g["cell_area_um2"]+boundary_area,4))
    (path / "graph.json").write_text(json.dumps(g, sort_keys=True)+"\n")
    return g


def dimensions(tile, profile):
    """Nominal width, nominal custom-row span, site count and rows per dot."""
    if profile == "folded":
        return (266., 266., 578, 24) if tile else (134., 134., 291, 24)
    if profile != "tight":
        raise ValueError("unsupported layout family")
    return (331.84, 310.08, 721, 28) if tile else (157.76, 157.76, 342, 28)


def floorplan(bottom, top, center=None, profile="tight"):
    """Place even numbers of alternating rows at each VSS interface."""
    if not (bottom > 0 and top > 0 and bottom % 2 == top % 2 == 0):
        raise ValueError("each HD strip needs an even number of rows")
    width, height, sites, rows = dimensions(center is not None, profile)
    height += 2.72*(bottom+top)
    core = f"unithddbl 5440 {rows}"
    if center is not None:
        if center <= 0 or center % 2:
            raise ValueError("center strip needs an even number of HD rows")
        height += 2.72*center
        core = f"{core} unithd 2720 {center} {core}"
    return f"""initialize_floorplan -site unithd -die_area {{0 0 {width+20:.3f} {height+20:.3f}}} \
    -core_area {{10 10 {width+10:.3f} {height+10:.3f}}}
set block [ord::get_db_block]
foreach row [$block getRows] {{odb::dbRow_destroy $row}}
foreach lib [[ord::get_db] getLibs] {{
    foreach site [$lib getSites] {{set sites([$site getName]) $site}}
}}
set y 10880
set r 0
foreach {{site height count}} {{unithd 2720 {bottom} {core} unithd 2720 {top}}} {{
    for {{set i 0}} {{$i < $count}} {{incr i}} {{
        set orient [expr {{$i % 2 == 0 ? "R0" : "MX"}}]
        odb::dbRow_create $block ROW_$r $sites($site) 10120 $y $orient HORIZONTAL {sites} 460
        incr r
        incr y $height
    }}
}}
"""


def route_tcl(guides=False, edge_grid=False):
    source = build.route_script(iteration_reports=True)
    for old, new in [
            ("-pin_pattern ^vdd$", "-pin_pattern {^(vdd|VPWR)$}"),
            ("-pin_pattern ^vss$", "-pin_pattern {^(vss|VGND)$}"),
            ("-signal met2-met5", "-signal met1-met5")]:
        if source.count(old) != 1:
            raise ValueError(f"unrecognized routing template at {old}")
        source = source.replace(old, new)
    if edge_grid:
        for layer in ("met4", "met5"):
            old = f"add_pdn_stripe -grid grid -layer {layer} -width 1.600"
            if source.count(old) != 1:
                raise ValueError("unexpected power mesh")
            source = source.replace(old, old.replace("1.600", "3.200 -extend_to_boundary"))
        source = source.replace("\npdngen\n", "\npdngen -skip_trim\n")
    if guides:
        marker = "report_wire_length -global_route -summary\n"
        if source.count(marker) != 1:
            raise ValueError("missing global route handoff")
        source = source.replace(marker, marker+"source guides.tcl\n")
    return source


def prepare(path, source=SOURCE, split=False, spares=False):
    g = write_inputs(path, source, split, spares)
    if g["design"] == "tile_reg":
        from surfing.registered_route.tile import placement
        bottom, center, top, tcl = placement(source, g)
        rows = [bottom, center, top]
    else:
        from surfing.registered_route.place import placement
        bottom, top, tcl = placement(source, g)
        center = None
        rows = [bottom, top]
    width, height, _, _ = dimensions(center is not None, g["profile"])
    core = [width, round(height+2.72*sum(rows), 3)]
    (path/"placement.tcl").write_text(tcl)
    (path/"floorplan.tcl").write_text(floorplan(bottom, top, center, g["profile"]))
    g.update(hd_rows=rows, core_um=core)
    (path/"graph.json").write_text(json.dumps(g, sort_keys=True)+"\n")
    return g


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--source", default="dot4_tight")
    parser.add_argument("--split", action="store_true",
                        help="give each early capture branch its own clock buffer on the folded tile")
    parser.add_argument("--spares", action="store_true",
                        help="load each split-tile capture leaf with a real clkinv_2 input")
    parser.add_argument("--edge-grid", action="store_true",
                        help="extend 3.2 µm met4 and met5 power stripes to the die edges")
    parser.add_argument("--guides", action="store_true",
                        help="replan long met2+ data guides before detailed routing")
    parser.add_argument("--leaf-guides", action="store_true",
                        help="also shorten long timing leaves within the spare capacity")
    parser.add_argument("--inputs-only", action="store_true")
    parser.add_argument("--place-only", action="store_true")
    args = parser.parse_args()
    if not all(re.fullmatch(r"[a-zA-Z0-9_-]+", k) for k in (args.name, args.source)):
        parser.error("invalid trial name")
    if args.leaf_guides and not args.guides:
        parser.error("--leaf-guides requires --guides")
    if args.spares and not args.split:
        parser.error("--spares requires --split")
    path = BUILD / args.name
    source = SOURCE.with_name(args.source)
    g = prepare(path, source, split=args.split, spares=args.spares)
    if args.edge_grid:
        (path/"edge_grid").touch()
    if args.leaf_guides:
        (path/"leaf_guides").touch()
    if args.guides:
        for name in ("guides.tcl", "guides.py"):
            shutil.copyfile(ROOT/"surfing/compact_repairs"/name, path/name)
    sys.path.insert(0, str(build.HERE))
    build.route(path, g, inputs_only=args.inputs_only, place_only=args.place_only,
                reserve=.10, custom_tcl=route_tcl(args.guides, args.edge_grid))
    if args.edge_grid and args.place_only and not args.inputs_only:
        from surfing.registered_route.audit import placed_grid
        (path/"grid.json").write_text(json.dumps(placed_grid(path), indent=2, sort_keys=True)+"\n")
    elif not args.inputs_only and not args.place_only:
        from surfing.registered_route.audit import summarize
        audit = summarize(source, path)
        (path/"audit.json").write_text(json.dumps(audit, indent=2)+"\n")


if __name__ == "__main__":
    main()
