"""Count generated HD cells and areas from lowered graphs before placement."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from surfing.compile import emit
from . import interface


def inventory(g, *, folded=True, weak=False):
    row = (0, emit.evaluate(g, 0)[1])
    d = emit.design(g, [row, row], folded=folded, weak=weak)
    a = interface.attach(d, interface.core(d))
    graph = a["graph"]
    kinds = graph["physical_kinds"]
    hd = Counter(
        kind.removeprefix(interface.HD) for kind in kinds.values() if kind.startswith(interface.HD)
    )
    return dict(
        name=g["name"],
        inputs=emit.launch_ids(g)[-1] + 1,
        outputs=len(g["outputs"]),
        depth=g["depth"],
        groups={k: len(v) for k, v in a["banks"].items()},
        clock_sinks=len(graph["nets"]["clk"]) - 1,
        hd_cells=dict(hd),
        added=sum(hd.values()),
        cells=len(kinds),
        core_cell_area_um2=graph["core_cell_area_um2"],
        boundary_area_um2=graph["boundary_area_um2"],
        cell_area_um2=graph["cell_area_um2"],
        devices_sha256=graph["deck_sha256"],
        graph_sha256=sha256(json.dumps(g, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("graphs", nargs="+", type=Path)
    emit.profile_options(p)
    args = p.parse_args()
    reports = [inventory(json.loads(f.read_bytes()), folded=not args.tight, weak=args.weak)
               for f in args.graphs]
    print(json.dumps(reports, indent=2, sort_keys=True))
