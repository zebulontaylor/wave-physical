"""Compare row occupancy, pin spans and estimated rail loads before routing."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_route.audit import rail_loads
from surfing.compact_route.squeeze import stats
from surfing.grouping.place import Rows
from surfing.pack_rows.place import compact, DX, DY, MARGIN
from surfing.padfree.route import template
from surfing.pre_rc.estimate import DEFAULT, estimate_net
from surfing.wires.report import digest, distribution


def inspect(layout, model):
    """Measure utilization on actual sites, including the partial last strip."""
    rows = Rows(layout)
    left, bottom, _, count, _ = layout.rows[0]
    sites = int(count)
    bins = []
    used = sum(rows.width.values())//DX
    for y in range(0, len(layout.rows), 4):
        for x in range(0, sites, 42):
            right = min(x+42, sites)
            top = min(y+4, len(layout.rows))
            a, b = int(left)+x*DX, int(left)+right*DX
            occupied = sum(max(0, min(end, b)-max(start, a))
                           for i in range(y, top)
                           for start, end in rows.row[int(bottom)+i*DY])
            bins.append(occupied / ((b-a)*(top-y)))
    rc = {net: estimate_net(layout, net, model)[0] for net, pins in layout.graph["nets"].items()
          if net[0] in "tn" and len(pins) > 1}
    loads = rail_loads(layout.graph, rc)
    core_sites = len(layout.rows)*sites
    edge = round(layout.graph["core_um"]*1000)
    return dict(core_edge_nm=edge, rows=len(layout.rows), sites_per_row=sites,
                utilization=round(used/core_sites, 7), local_utilization=distribution(bins),
                occupied_um2=round(used*DX*DY/1e6, 4), row_area_um2=round(core_sites*DX*DY/1e6, 4),
                die_area_um2=(edge+2*MARGIN)**2/1e6,
                placement_sha256=sha256(layout.tcl().encode()).hexdigest(),
                hpwl_um=stats(layout), estimated_pair_delta_ff=loads["pair_delta_ff"])


def compare(source, edges):
    before, _ = template(source)
    model = json.loads(DEFAULT.read_text())
    trials = []
    for edge in edges:
        trial = deepcopy(before)
        compact(trial, edge)
        trials.append(inspect(trial, model))
    return dict(model_sha256=digest(DEFAULT), source=source.name,
                source_sha256=digest(source / "placed.def"),
                padfree=inspect(before, model), trials=trials)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--edges-nm", type=int, nargs="+", default=[136000, 134000, 131440, 130560])
    args = parser.parse_args()
    print(json.dumps(compare(args.source, args.edges_nm), indent=2, allow_nan=False))
