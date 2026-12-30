"""Independently count LEF sites and occupied rows from the routed DEFs."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.estimate import HD, PHYSICAL, SITE, digest
from surfing.area.fanout import load
from surfing.area.routes import BUILD, read, sites

PREFIX = "sky130_fd_sc_hd__"


def placement(path, single, double):
    """Use the row at the instance origin to check height, grid and overlap."""
    text = path.read_text()
    header, block = text.split("\nCOMPONENTS ")
    if "UNITS DISTANCE MICRONS 1000 ;" not in header:
        raise ValueError("Expected nanometre DEF coordinates")
    die = re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", header)
    rows = {}
    for site, x, y, n in re.findall(
            r"^ROW \S+ (unithd|unithddbl) (\d+) (\d+) (?:N|FS) DO (\d+) BY 1 STEP 460 0 ;", header, re.M):
        rows[int(y)] = int(x), int(n), 1 if site == "unithd" else 2
    if not rows or len(rows) != header.count("\nROW "):
        raise ValueError("Missing or duplicate rows")
    top = min(rows)
    for y, (_, _, factor) in sorted(rows.items()):
        if y != top:
            raise ValueError("Rows overlap or leave a gap")
        top += factor*2720
    total, *cells = block.split("\nEND COMPONENTS")[0].splitlines()
    occupied, counts = set(), Counter()
    for line in cells:
        fields = line.split()
        master = fields[2]
        x, y = map(int, fields[-5:-3])
        start, length, height = rows[y]
        column, offset = divmod(x-start, 460)
        widths = single if height == 1 else double
        span = widths[master.removeprefix(PREFIX)]
        if offset or column < 0 or column+span > length or (height == 1) != master.startswith(PREFIX):
            raise ValueError(f"Off-grid or wrong row for {master}")
        for i in range(column, column+span):
            if (y, i) in occupied:
                raise ValueError(f"Overlapping cell at row {y} site {i}")
            occupied.add((y, i))
        counts[master] += 1
    if int(total.split()[0]) != len(cells):
        raise ValueError("Missing cells")
    return dict(counts=counts, def_sha256=digest(path), die_um=[int(x)/1000 for x in die.groups()],
                rows_um2=round(SITE*sum(n*h for _,n,h in rows.values()), 4))


def pipelines():
    lef = Path(os.environ["SKY130HD"])/"sky130hd_std_cell.lef"
    if digest(lef) != HD["sha256"][lef.name]:
        raise ValueError("Expected the pinned HD LEF")
    widths = sites(lef, 2.72)
    result = {}
    for name in ("pipe2d", "pipe8"):
        path = PHYSICAL/"build/trials"/name/"route/tiledcompact_pipe"
        route = load(f"../pareto/route/{name}.json")
        raw = placement(path/"routed.def", widths, {})
        counts = {k.removeprefix(PREFIX):n for k,n in raw.pop("counts").items()}
        logical = Counter(re.findall(r"^\s*sky130_fd_sc_hd__(\w+)\s", (path/"routed.v").read_text(), re.M))
        if logical != {k:n for k,n in counts.items() if not k.startswith(("tapvpwrvgnd_", "fill_"))}:
            raise ValueError("DEF cells differ from routed netlist")
        hashes = {k:digest(path/k) for k in ("routed.v", "routed.spef")}
        if any(route["sha256"][k] != v for k,v in hashes.items()):
            raise ValueError("Stale pipeline build")
        result[name] = dict(raw, counts=counts, sha256=hashes, sites={k:widths[k] for k in counts})
    return result


def mixed(path):
    """Recover the cell inventory from the placed DEF and the combined LEF."""
    lef = path/"cells.lef"
    single, double = sites(lef, 2.72), sites(lef, 5.44)
    graph = read(path/"graph.json")
    raw = placement(path/"placed.def", single, double)
    if raw["counts"] != graph["counts"] or raw["counts"] != Counter(graph["physical_kinds"].values()):
        raise ValueError("Placed cells differ from the physical graph")
    area = sum((single[k.removeprefix(PREFIX)] if k.startswith(PREFIX) else 2*double[k])*n
               for k,n in raw["counts"].items())
    rounded_area = round(area*SITE, 4)
    if rounded_area != graph["cell_area_um2"]:
        raise ValueError("Occupied area mismatch")
    return dict(raw, occupied_um2=rounded_area, lef_sha256=digest(lef), graph_sha256=digest(path/"graph.json"))


def assist_pairs(graph):
    """Count full adders that can retain a single existing assist connection."""
    pairs = {}
    for kind, pins in graph["cells"].values():
        if kind in ("smaj", "sxor3"):
            key = tuple(pins[p] for p in ("at", "af", "bt", "bf", "ct", "cf"))
            found = pairs.setdefault(key, {})
            if kind in found:
                raise ValueError("Ambiguous full-adder inputs")
            found[kind] = pins["fast"]
    if any(pair.keys() != {"smaj", "sxor3"} for pair in pairs.values()):
        raise ValueError("Unmatched full-adder inputs")
    return sum(p["smaj"] == p["sxor3"] for p in pairs.values()), len(pairs)


def verify(path, record):
    """Match the physical graph and both DEFs against the archived route."""
    lef = path/"cells.lef"
    single, double = sites(lef, 2.72), sites(lef, 5.44)
    placed = mixed(path)
    if (placed["graph_sha256"] != record["sha256"]["graph.json"]
            or placed["lef_sha256"] != record["sha256"]["cells.lef"]
            or placed["occupied_um2"] != record["cell_area_um2"]):
        raise ValueError("Routed graph or LEF differs from archive")
    if path.name == "tile_reg" and assist_pairs(read(path/"graph.json")) != (156, 216):
        raise ValueError("Updated full-adder pairing needs a new area comparison")
    for filename, raw in (("placed.def", placed), ("routed.def", placement(path/"routed.def", single, double))):
        if (raw["counts"] != record["counts"] or raw["def_sha256"] != record["sha256"][filename]
                or raw["rows_um2"] != record["placed_core_area_um2"]):
            raise ValueError(f"Unmatched placement for {filename}")
    return placed["die_um"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-routes", action="store_true")
    parser.add_argument("--registered-placement", action="store_true")
    args = parser.parse_args()
    if args.registered_placement:
        result = mixed(BUILD/"registered_route/tile_reg")
        print(json.dumps(result, indent=2, sort_keys=True))
    elif args.check_routes:
        for trial, source in (("cut2_tx2", "compact_route"), ("cut2_guide", "compact_repairs"),
                              ("dot4_tight", "compact_route"), ("dot4_padfree", "padfree"),
                              ("dot4_pack134", "pack_rows")):
            row = load(f"{source}/{trial}.json")
            if verify(BUILD/"compact_route"/trial, row) != row["die_um"]:
                raise ValueError("Wrong held die")
        for trial in ("dot4_reg", "tile_reg"):
            row = load(f"registered_route/{trial}.json")
            if verify(BUILD/"registered_route"/trial, row["route"]) != row["layout"]["die_um"]:
                raise ValueError("Wrong registered die")
    else:
        print(json.dumps(pipelines(), indent=2, sort_keys=True))
