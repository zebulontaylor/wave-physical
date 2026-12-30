"""Replay the folded TT680 burst with resistors on both supply networks."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

from surfing.assembly.geometry import BUILD, TECH
from surfing.folded_rc.run import prepare, simulate, stage
from surfing.power_grid.current import HERE
from surfing.power_grid.grid import circuit, read_grid, technology
from surfing.power_grid.report import digest

ROUTE = BUILD/"compact_route/dot4_folded"
BASE = HERE.parent/"folded_rc/evidence/routed_tt680.json"


def local_return(text):
    """Expose the MOS and extracted capacitor returns on a new subcircuit pin."""
    rows = []
    for line in text.splitlines():
        tokens = line.split()
        if not tokens or tokens[0] == ".ends":
            rows.append(line)
            continue
        if "pg_return" in tokens:
            raise ValueError("reserved rail name")
        if tokens[0] == ".subckt" and tokens[-1] == "vdd":
            rows.append(line+" pg_return")
            continue
        count = {"M": 4, "C": 2}.get(line[0])
        if not count or len(tokens) <= count+1:
            raise ValueError(f"unsupported extracted device {line}")
        for i in range(1, count+1):
            if tokens[i] == "0":
                tokens[i] = "pg_return"
        rows.append(" ".join(tokens))
    # Shorting all returns to zero must recover every original device terminal.
    restored = [row.removesuffix(" pg_return") if row.startswith(".subckt ")
                else row.replace("pg_return", "0") for row in rows]
    if [s.split() for s in restored] != [s.split() for s in text.splitlines()]:
        raise ValueError("local return changed a device")
    return "\n".join(rows)+"\n"


def attach(d, grid, graph, tech):
    """Clamp each met4 and met5 end and attach loads at the met1 pin centers."""
    grids, cells, die, _ = grid
    rail_nodes = {}
    resistors = []
    saved = set()
    branches = []
    for net, supply in (("VDD", "vdd"), ("VSS", "0")):
        edges, ends, pins = circuit(grids[net], cells, net, die, tech)
        feeds = set(ends["met4"]+ends["met5"])

        def node(point):
            layer, x, y = point
            return supply if point in feeds else f"pg_{net.lower()}_{layer}_{x}_{y}"

        rail_nodes[net] = {name: node(p) for name, p in pins.items()}
        for a, b, layer, resistance, limit in edges:
            left, right = node(a), node(b)
            if left == right:
                raise ValueError("strap collapsed between equal feeds")
            saved.update((left, right))
            ohms = f"{resistance:.12g}"
            resistors.append(f"Rpg{len(resistors)} {left} {right} {ohms}")
            branches.append((left, right, layer, float(ohms), limit))
    saved -= {"vdd", "0"}
    if "pg_" in d["deck"] or "Rpg" in d["deck"]:
        raise ValueError("reserved power grid names")
    rows, seen = [], set()
    for line in d["deck"].splitlines():
        if line.startswith("X"):
            fields = line.split()
            name, master = fields[0].lower(), fields[-1]
            if (name in seen or fields[-2] != "vdd" or graph["physical_kinds"][name] != master):
                raise ValueError(f"unexpected supply or master at {name}")
            seen.add(name)
            fields[-2:-1] = [rail_nodes["VDD"][name], rail_nodes["VSS"][name]]
            line = " ".join(fields)
        rows.append(line)
    if seen != cells.keys() or seen != graph["physical_kinds"].keys():
        raise ValueError("unmatched loads")
    # Short all the new rails. No stimulus, SPEF element, device or signal
    # terminal may differ from the control after that substitution.
    for original, connected in zip(d["deck"].splitlines(), rows, strict=True):
        tokens = connected.split()
        if connected.startswith("X"):
            if not (tokens[-3].startswith("pg_vdd_") and tokens[-2].startswith("pg_vss_")):
                raise ValueError(f"wrong rail polarity at {tokens[0]}")
            tokens[-3:-1] = ["vdd"]
        if tokens != original.split():
            raise ValueError(f"changed signal circuit at {original}")
    saves = [f".save v({n})" for n in sorted(saved)]
    index = rows.index(".control")
    rows[index:index] = resistors+saves
    files = {name: local_return(content) for name, content in d["cell_files"].items()}
    result = dict(d, cell_files=files, deck="\n".join(rows)+"\n")
    return result, rail_nodes, branches


def design(route=ROUTE, pdk=TECH.parent):
    ref = json.loads(BASE.read_text())
    d = prepare(route, 680, read=1960)
    if (sha256(d["deck"].encode()).hexdigest() != ref["deck_sha256"]
            or any(sha256(v.encode()).hexdigest() != ref["includes_sha256"][k]
                   for k, v in d["cell_files"].items())):
        raise ValueError("changed ideal control")
    graph = json.loads((route/"graph.json").read_text())
    layout = read_grid(route)
    d, loads, branches = attach(d, layout, graph, technology(pdk))
    d["annotation"]["supply"] = dict(
        resistors=len(branches), ideal_deck=ref["deck_sha256"],
        routed_def=digest(route/"routed.def"), cells_lef=digest(route/"cells.lef"),
        contacts="both ends of every met4 and met5 stripe")
    return d, loads, branches


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    d, loads, branches = design()
    stage(d, args.dest)
    print(d["annotation"]["supply"], flush=True)
    if args.simulate:
        simulate(args.dest)
