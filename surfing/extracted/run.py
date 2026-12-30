"""Apply extracted signal wires to the connected SKY130 datapath."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SURF = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SURF.parent))

from surfing.tile import run as tile
from surfing.extracted.network import annotate

BUILD = tile.sweep.BUILD / "extracted"


def layout_models(d, graph, cells):
    """Use measured geometry and cell capacitances only with matching abstracts."""
    from surfing.layout.deck import shared, remap

    layout = SURF / "layout"
    logic = ("cells.lef", "rails.spice")
    for stem in ("tracks", "raised"):
        lef = layout / (stem+".lef")
        if lef.exists() and graph.get("layout_sha256") == sha256(lef.read_bytes()).hexdigest():
            logic = (lef.name, stem+".spice")
            break
    selected = [("layout", *logic)]
    if cells == "all":
        selected.append(("support", "support.lef", "support.spice"))
        if "straps_sha256" in graph:
            selected.append(("straps", "boost.lef", "boost.spice"))
        if "io/fanout.spice" in d["libs"]:
            selected.append(("alternate", "alternate.lef", "fanout.spice"))
    if "fused/parity.spice" in d["libs"]:
        selected.append(("alternate", "alternate.lef", "parity.spice"))
    d["cell_files"] = {}
    for label, lef, model in selected:
        if sha256((layout / lef).read_bytes()).hexdigest() != graph.get(label + "_sha256"):
            raise ValueError(f"{lef} differs from the route")
        # The sizing helper expects the selected data library at rails.spice.
        filename = "rails.spice" if label == "layout" else model
        d["cell_files"][filename] = shared((layout / model).read_text())
    d["deck"] = d["deck"].replace('"dual.spice"', '"rails.spice"')
    d["libs"] = [lib for lib in d["libs"] if lib != "cells/dual.spice"
                 and Path(lib).name not in d["cell_files"]]
    if cells == "all":
        d["deck"] = remap(d["deck"].replace('.include "io.spice"\n.include "chain.spice"',
                                           '.include "support.spice"'))
        if "boost.spice" in d["cell_files"]:
            d["deck"] = d["deck"].replace('.include "support.spice"',
                '.include "support.spice"\n.include "boost.spice"')
        d["libs"] = [lib for lib in d["libs"] if lib not in ("io/io.spice", "pulses/chain.spice")]
    d["annotation"]["layout_cells"] = cells
    d["annotation"]["layout_models"] = [model for _, _, model in selected]


def prepare(route, corner="tt", count=3, step=None, period=None, coupled=False,
            regroup=None, ideal=False, cells="schematic"):
    graph = json.loads((route / "graph.json").read_text())
    name = graph.get("design", "tile")
    params = dict(by_output=graph.get("by_output", False), wn=graph.get("wn", .8))
    if "topology" in graph:
        import optimized
        params["graph_obj"] = optimized.build(name, graph["topology"])
    if regroup and sha256((regroup / "placed.def").read_bytes()).hexdigest() != graph.get(
            "source_placement_sha256"):
        raise ValueError("regrouping needs the original placement")

    def design(**kwargs):
        d = tile.design(name, **params, **kwargs)
        if regroup:
            from surfing.grouping.group import regroup as reorder
            grouping = {k: True for k in ("localize", "pair_taps", "shorten") if graph.get(k)}
            d["deck"] = reorder(d["deck"], regroup, **grouping)
        if "stretch_taps" in graph:
            from surfing.wires.build import stretch
            d["deck"] = stretch(d["deck"], graph["stretch_taps"])
        return d

    if sha256(design()["deck"].encode()).hexdigest() != graph["deck_sha256"]:
        raise ValueError("route generated from a different SPICE deck")
    burst = tile.analog(name)
    words = burst + [burst[-1]]
    d = design(corner=corner, step=step, period=period, words=words[:count], energy=True)
    if ideal:
        d["annotation"] = {"route": route.name, "ideal": True}
    else:
        d = annotate(d, route, coupled)
    if "topology" in graph:
        d["annotation"]["topology"] = graph["topology"]
    if cells != "schematic":
        layout_models(d, graph, cells)
    if ideal:
        return d
    # In batch mode ngspice streams each saved step directly to disk.
    prefix, control = d["deck"].split(".control\n")
    tran, = (s for s in control.splitlines() if s.startswith("tran "))
    d["deck"] = prefix + ".control\nset num_threads=1\n.endc\n." + tran + "\n.end\n"
    return d


def simulate(dest):
    with (dest / "run.log").open("w") as log:
        subprocess.run(["ngspice", "-b", "-n", "-r", "trace.raw", "run.sp"],
                       env={**os.environ, "OMP_NUM_THREADS": "1", "OMP_THREAD_LIMIT": "1",
                            "OPENBLAS_NUM_THREADS": "1"},
                       cwd=dest, stdout=log, stderr=subprocess.STDOUT, check=True)
    text = (dest / "run.log").read_text().lower()
    if any(s in text for s in ("warning", "error", "abort")) or "no. of data rows" not in text:
        raise RuntimeError(f"check {dest / 'run.log'}")


def stage(d, dest):
    dest.mkdir(parents=True, exist_ok=False)
    tile.stage_deck(d, dest)
    for name, contents in d.get("cell_files", {}).items():
        (dest / name).write_text(contents)


def retime(d, double, stretch, stretch_tx, drive):
    """Replay the timing-only ladder and shaper edits on connected data."""
    from surfing.layout.deck import remap
    from surfing.tree.routed import double_spine, size_ladder, stretch_pulses

    rows = d["deck"].splitlines()
    positions = [i for i, line in enumerate(rows) if re.match(r"Xb\d+_", line)]
    cells = [rows[i].lower().replace("surf_tap_240", "surf_tap wn=2.4") for i in positions]
    edits = {}
    if stretch:
        edits["stretch"] = stretch_pulses(cells)
    if stretch_tx:
        edits["stretch_tx"] = stretch_pulses(cells, tx=True)
    if double:
        edits["double_spine"] = double_spine(cells)
    if d["annotation"].get("layout_cells") == "all":
        cells = remap("\n".join(cells)).splitlines()
        if drive:
            body = (SURF/"layout/drive.spice").read_text()
            from surfing.layout.deck import shared
            d = dict(d, cell_files={**d["cell_files"], "drive.spice": shared(body)})
            model = rows.index('.include "support.spice"')
            rows[model] += '\n.include "drive.spice"'
    if drive:
        edits["spine_drive"] = size_ladder(cells, False, True)
    for i, line in zip(positions, cells):
        rows[i] = "X"+line[1:]
    index = rows.index(".control")
    rows[index:index] = cells[len(positions):]
    return dict(d, deck="\n".join(rows)+"\n", annotation=dict(d["annotation"], **edits))


def tune(d, route, boost=False, taper=False, tap_budget=None, *, double=False, stretch=False,
         stretch_tx=False, drive=False, front=.8):
    """Test parallel timing drivers and a wider launch pulse on the same wires."""
    physical = d["annotation"].get("routed_boost")
    if tap_budget is not None and (tap_budget <= 0 or not boost or physical is not None):
        raise ValueError("tap budget needs a positive value and an unrouted --boost plan")
    if physical and not boost:
        raise ValueError("use --boost to reproduce the routed timing drivers")
    if drive and double:
        raise ValueError("choose one method of strengthening the ladder")
    if (stretch or stretch_tx) and d["annotation"].get("routed_stretch_taps"):
        raise ValueError("the routed deck already includes timing delay inverters")
    if front != .8 and not taper:
        raise ValueError("--front requires --taper")
    if not (boost or taper or double or stretch or stretch_tx or drive):
        return d
    if d["annotation"].get("ideal"):
        raise ValueError("timing substitutions require routed wires")
    if double or stretch or stretch_tx or drive:
        d = retime(d, double, stretch, stretch_tx, drive)
    if boost and physical is not None:
        gains = physical
    elif boost:
        from surfing.tree.routed import boost_cells
        caps = json.loads((route / "rc.json").read_text())
        plan = boost_cells(["x" + node for node in caps], caps, tap_budget or 48)
        gains = plan["gains"]
    else:
        gains = {}
    lines = []
    copied = {}
    count = 0
    rows = d["deck"].splitlines()
    if taper:
        from surfing.tree.routed import size_ladder
        size_ladder(rows, True, False, front=front)
    for line in rows:
        if line.startswith("X"):
            key = line.split()[0][1:].lower()
            if taper and re.fullmatch(r"b\d+_(neg[01]|clk[12])", key):
                count += 1
            if key in gains:
                copied[key] = gains[key]
                if "boost.spice" in d.get("cell_files", {}):
                    line += f"_{gains[key]}x"
                else:
                    for j in range(1, gains[key]):
                        lines.append(f"Xcopy{j}_{line}")
        lines.append(line)
    if "active_cells" not in d:
        if copied != gains or (taper and count != 4*len(d["pins"]["spines"])):
            raise ValueError("incomplete timing edits")
    extra = dict(parallel_gains=copied, tapered_inverters=count)
    if front != .8:
        extra["front_wn_um"] = front
    if tap_budget is not None:
        extra["tap_budget_ff"] = tap_budget
    if boost and physical is None and "active_cells" not in d:
        extra["added_timing_area_um2"] = plan["area_um2"]
    return dict(d, deck="\n".join(lines)+"\n", annotation=dict(d["annotation"], **extra))


def widen_buffers(d, *, xor=False):
    """Delay reset on single-strength buffers and optionally early XOR operands."""
    layout = "rails.spice" in d.get("cell_files", {})
    if d["annotation"].get("ideal") or (not layout and "cells/dual.spice" not in d["libs"]):
        raise ValueError("wide buffers need routed wires and a dual-rail library")
    if layout:
        raised = "raised.spice" in d["annotation"]["layout_models"]
        library = "drive/wsbuf_raised.spice" if raised else "drive/wsbuf.spice"
    else:
        library = "cells/width/width.spice"
    original = '.include "rails.spice"' if layout else '.include "dual.spice"'
    include = f'.include "{Path(library).name}"'
    deck = d["deck"].replace(original, original + '\n' + include)
    deck, count = re.subn(r"^(Xg\d+ .*) sbuf$", r"\1 wsbuf", deck, flags=re.M)
    if not count or deck.count(include) != 1:
        raise ValueError("incomplete buffer substitutions")
    body = (SURF / library).read_bytes()
    result = dict(d, deck=deck, annotation=dict(d["annotation"], wide_buffers=count,
                  wide_sha256=sha256(body).hexdigest()))
    if layout:
        from surfing.layout.deck import shared
        result["cell_files"] = {**d["cell_files"], Path(library).name: shared(body.decode())}
    else:
        result["libs"] = [*d["libs"], library]
    if xor:
        gates = {n["id"]: n for n in d["graph"]["nodes"]}
        selected = set()
        for gate in gates.values():
            if gate["op"] != "sxor" or not all(a in gates for a in gate["args"]):
                continue
            operands = {gates[a]["op"]: a for a in gate["args"]}
            if set(operands) == {"sxor", "sbuf"}:
                selected.add(operands["sxor"])
        lines = result["deck"].splitlines()
        changed = 0
        for i, line in enumerate(lines):
            match = re.fullmatch(r"Xg(\d+) .* sxor", line)
            if match and int(match[1]) in selected:
                lines[i] = line.removesuffix("sxor")+"wsxor"
                changed += 1
        if not changed:
            raise ValueError("no eligible single-strength XORs")
        if layout:
            if not raised:
                raise ValueError("the wide XOR layout needs raised pin access")
            xor_lib = "wsxor_raised.spice"
            result["cell_files"][xor_lib] = shared((SURF/"drive"/xor_lib).read_text())
            lines.insert(lines.index(include)+1, f'.include "{xor_lib}"')
        result["annotation"]["wide_xors"] = changed
        result["deck"] = "\n".join(lines)+"\n"
    return result


def circuit_options(parser):
    parser.add_argument("route", type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--regroup", type=Path)
    parser.add_argument("--cells", choices=("schematic", "logic", "all"), default="schematic")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--resize", action="store_const", const="schematic")
    size.add_argument("--resize-extracted", action="store_const", const="layout", dest="resize")
    parser.add_argument("--resize-tx", action="store_true")
    parser.add_argument("--augment-tx", action="store_true",
                        help="keep routed TX sizes and strengthen extra loads above 30 fF")
    parser.add_argument("--wide", action="store_true", help="delay reset on single-strength buffers")
    parser.add_argument("--wide-xor", action="store_true",
                        help="apply --wide and delay XOR operands paired with a buffer")
    parser.add_argument("--boost", action="store_true")
    parser.add_argument("--tap-budget", type=int, help="fF per logic tap with --boost, default 48")
    parser.add_argument("--taper", action="store_true")
    parser.add_argument("--front", type=float, choices=(.7, .8), default=.8,
                        help="launch width in µm with --taper")
    ladder = parser.add_mutually_exclusive_group()
    ladder.add_argument("--double-spine", action="store_true", help="parallel ladder after two pairs")
    ladder.add_argument("--drive", action="store_true", help="use 1.3 µm ladder after two pairs")
    parser.add_argument("--stretch", action="store_true", help="delay the logic tap falling edges")
    parser.add_argument("--stretch-tx", action="store_true", help="delay the launch tap falling edges")


def trial(parser, args, **options):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.name):
        parser.error("use a single build directory name")
    if any(x is not None and x <= 0 for x in (args.step, options.get("period"))):
        parser.error("time step and period must be positive")
    if (args.resize or args.resize_tx or args.augment_tx) and args.ideal:
        parser.error("sizing needs extracted wires")
    if args.resize == "schematic" and args.cells != "schematic":
        parser.error("use --resize-extracted with layout-based cells")
    d = prepare(args.route, step=args.step, regroup=args.regroup, ideal=args.ideal,
                cells=args.cells, **options)
    placed = d["annotation"].get("routed_data")
    if placed and not args.resize:
        parser.error("use --resize or --resize-extracted with the routed data cells")
    if args.resize:
        from surfing.drive.resize import resize
        d = resize(d, args.route, extracted=args.resize == "layout")
        if placed:
            found = {}
            for row in d["deck"].splitlines():
                key = re.fullmatch(r"(Xg\d+) .* (?:\w+_x|strength=)([234])", row)
                if key:
                    found[key[1].lower()] = int(key[2])
            if placed != found:
                raise ValueError("routed data strength differs from the deck")
    if args.resize_tx or args.augment_tx:
        from surfing.drive.tx import resize_tx
        d = resize_tx(d, args.route, augment=args.augment_tx)
    if args.wide or args.wide_xor:
        d = widen_buffers(d, xor=args.wide_xor)
    ann = d["annotation"]
    if ("routed_tx" in ann and set(ann["routed_tx"]) | set(ann.get("extra_tx", []))
            != set(ann.get("tx_drive_ff", {}))):
        parser.error("use --resize-tx with the routed transmitter plan")
    return d


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    circuit_options(parser)
    parser.add_argument("--corner", choices=tile.CORNERS, default="tt")
    parser.add_argument("--count", type=int, choices=range(2, 7), default=3)
    parser.add_argument("--step", type=int)
    parser.add_argument("--period", type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--coupled", action="store_true")
    mode.add_argument("--ideal", action="store_true")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--stage-only", action="store_true")
    action.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    dest = BUILD / args.name
    d = trial(parser, args, corner=args.corner, count=args.count,
              period=args.period, coupled=args.coupled)
    d = tune(d, args.route, args.boost, args.taper, args.tap_budget,
             double=args.double_spine, stretch=args.stretch, drive=args.drive, front=args.front,
             stretch_tx=args.stretch_tx)
    if not args.measure_only:
        stage(d, dest)
        print(dest, d["annotation"], flush=True)
        if args.stage_only:
            return
        (tile.simulate if args.ideal else simulate)(dest)
    from surfing.extracted.check import measure
    result = measure(d, dest)
    report = dest / "results.json"
    report.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["verdict"], report)
    return int(result["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
