"""Compare supply feed points on an existing compact surfing layout."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from surfing.assembly.geometry import BUILD, TECH
from surfing.power_grid.current import HERE, reference, verify
from surfing.power_grid.grid import circuit, read_grid, solve, technology

# The last row models four dots on the placed grid, independent of signal routing.
TRIALS = [
    ("compact_route/dot4_padfree", "dot4_padfree", 1, "routed.def"),
    ("compact_route/dot4_pack134", "dot4_pack134", 1, "routed.def"),
    ("compact_route/dot4_folded", "dot4_folded", 1, "routed.def"),
    ("registered_route/dot4_reg", "dot4_reg", 1, "routed.def"),
    ("compact_route/cut2_guide", "cut2_guide", 1, "routed.def"),
    ("registered_route/tile_reg", "tile_reg", 1, "routed.def"),
    ("compact_route/cut2_folded", "dot4_folded", 4, "placed.def"),
]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def case(layout, tech, current_ma, witness, feed="45", extend=False, widen="", equal=False):
    grids, cells, die, assists = layout
    weights = {n: 1 if equal else cell[3] for n, cell in cells.items()}
    total = sum(weights.values())
    draws = {n: unscaled*current_ma/total for n, unscaled in weights.items()}
    losses = {}
    peaks = defaultdict(float)
    hotspots = {}
    above = Counter()
    for net, grid in grids.items():
        edges, ends, loads = circuit(grid, cells, net, die, tech, extend,
                                     ["met"+layer for layer in widen])
        feeds = [point for layer in feed for point in ends["met"+layer]]
        losses[net], amps = solve(edges, feeds, loads, draws)
        for (a, b, layer, _, limit), ma in zip(edges, amps, strict=True):
            if ma > limit:
                above[layer] += 1
            if ma > peaks[layer]*limit:
                peaks[layer] = ma/limit
                hotspots[layer] = [net, *a[1:], *b[1:], round(ma, 4)]
    vdd, vss = losses["VDD"], losses["VSS"]
    loop = {n: vdd[n]+vss[n] for n in cells}
    mismatch = {pin: abs(loop[d]-loop[s]) for pin, (d, s) in assists.items()}
    result = dict(loop_mv=[round(min(loop.values()), 3), round(max(loop.values()), 3)],
                  worst_cell=max(loop, key=loop.get),
                  max_assist_mismatch_mv=round(max(mismatch.values()), 3),
                  max_ratio={k: round(r, 4) for k, r in sorted(peaks.items())},
                  above=dict(sorted(above.items())))
    if not equal and not widen and not extend and feed in ("5", "45"):
        result["worst_branch_nm_ma"] = {key: hotspots[key] for key in ("met1", "via", "via4")}
        result["max_loss_mv"] = {k: round(max(v.values()), 3) for k, v in losses.items()}
        if witness:
            d, s = assists[witness]
            result["weak_assist"] = dict(pin=witness, driver=d, sink=s,
                                         driver_vdd_loss_mv=round(vdd[d], 3),
                                         sink_vss_rise_mv=round(vss[s], 3),
                                         sink_loop_loss_mv=round(loop[s], 3))
    return result


def report(folder, source, copies, filename, tech):
    evidence = reference(source)
    measured = json.loads((HERE/"current.json").read_text())[source]
    verify(measured, evidence)
    current_ma = max(measured["period_ma"])*copies
    layout = read_grid(folder, filename)
    grids, cells, die, assists = layout
    hashes = {k: digest(folder/k) for k in (filename, "cells.lef", "graph.json")}
    witness = None
    if folder.name == measured["route"]:
        if (hashes["graph.json"] != evidence["annotation"]["graph_sha256"]
                or digest(folder/"routed.spef") != evidence["annotation"]["spef_sha256"]):
            raise ValueError("ideal-source waveform is from a different route")
        witness = evidence["quality"]["timing"]["min_peak"]["pin"]
    meshes = {}
    for net, (lines, vias) in grids.items():
        meshes[net] = dict(stripes={k: len(v) for k, v in lines.items()},
                           widths_nm={k: sorted({s[2] for s in v.values()}) for k, v in lines.items()},
                           cuts={k: sum(v.values()) for k, v in vias.items()})
    cases = {"met5": dict(feed="5"), "met4": dict(feed="4"), "both": {},
             "both_equal": dict(equal=True), "die": dict(extend=True)}
    if all(m["widths_nm"][k] == [1600] for k in ("met4", "met5") for m in meshes.values()):
        for layers in ("5", "4", "45"):
            cases["die_wide"+layers] = dict(extend=True, widen=layers)
        cases["die_wide4_equal"] = dict(extend=True, widen="4", equal=True)
    return dict(sha256=hashes, die_nm=list(die), active_cells=len(cells), assists=len(assists),
                current_case=source, copies=copies, current_ma=round(current_ma, 6), grid=meshes,
                cases={k: case(layout, tech, current_ma, witness, **args)
                       for k, args in cases.items()})


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--pdk", type=Path, default=TECH.parent)
    parser.add_argument("--build", type=Path, default=BUILD)
    parser.add_argument("--trial", type=Path)
    parser.add_argument("--source")
    parser.add_argument("--copies", type=int, default=1)
    parser.add_argument("--placed", action="store_true")
    args = parser.parse_args()
    tech = technology(args.pdk)
    if args.trial:
        if not args.source or args.copies < 1:
            parser.error("--trial requires --source and a positive number of copies")
        trials = [(str(args.trial.resolve()), args.source, args.copies,
                   "placed.def" if args.placed else "routed.def")]
    else:
        trials = TRIALS
    pdks = ("sky130hd.tlef", "sky130_fd_sc_hd__nom.tlef")
    result = dict(pdk_sha256={f: digest(args.pdk/f) for f in pdks}, resistance=tech[0],
                  dc_limits=tech[1], layouts={})
    for path, key, copies, filename in trials:
        folder = args.build/path
        result["layouts"][folder.name] = report(folder, key, copies, filename, tech)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
