"""Sum the generated logic, interface and timing cell footprints of a bit graph."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from surfing.wires.build import SITE, read_macros
from .emit import ARITY, design, evaluate, layout, levels, libraries, metadata, profile_options


def inventory(g, *, folded=True, weak=False, selection=None):
    layers = levels(g)
    # Cell placement depends only on the topology. Use a constant input to
    # construct the same circuit without external test vectors or ngspice.
    d = layout(design(g, [(0, evaluate(g, 0)[1])]*2, folded=folded, weak=weak, selection=selection))
    counts = Counter(d["physical_kinds"].values())
    footprints, devices, widths = Counter(), Counter(), {}
    hashes = {}
    for lef, names in libraries(d):
        cells = json.loads(lef.with_suffix(".json").read_text())["cells"]
        hashes[lef.name] = sha256(lef.read_bytes()).hexdigest()
        read_macros(lef.read_text(), widths, names, interfaces=d.get("interfaces"))
        for kind in names:
            op = kind.removesuffix("_static")
            family = ("relays" if op == "sbuf" else "logic" if op in ARITY
                      else "io" if kind in ("surf_rx", "surf_tx", "surf_tx2") else "timing")
            footprints[family] += widths[kind]*counts[kind]
            devices[family] += cells[kind]["drawn_fets"]*counts[kind]
    if widths.keys() != counts.keys():
        raise ValueError("missing physical width")
    return dict(name=g["name"], graph_sha256=metadata(d)["graph_sha256"], lef_sha256=hashes,
                levels=list(map(len, layers)), spines=len(d["pins"]["spines"]),
                gates=len(g["nodes"]), instances=sum(counts.values()), counts=counts,
                devices=devices, area_um2={k: round(v*SITE, 4) for k, v in footprints.items()},
                cell_area_um2=round(sum(footprints.values())*SITE, 4))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graphs", nargs="+", type=Path)
    profile_options(p)
    p.add_argument("--fast-plan", type=Path, help="use a gate assignment from compile.fast_search")
    args = p.parse_args()
    from .fast import load
    rows = []
    for path in args.graphs:
        g = json.loads(path.read_text())
        selection = load(args.fast_plan, g) if args.fast_plan else None
        rows.append(inventory(g, folded=not args.tight, weak=args.weak, selection=selection))
    print(json.dumps(rows, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
