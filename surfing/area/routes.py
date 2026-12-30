"""Reconcile routed cells and placement rows against the area estimates."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.estimate import HD, HERE, PHYSICAL, SITE, SURF, digest, pad_cost

BUILD = PHYSICAL/"build/surfing"
R3 = PHYSICAL.parent/"wave-lab/reports/calibration/robust/validation/tile_r3"
REFERENCES = {"compact_cut15": PHYSICAL.parent/"wave-eda/variation/results/compact_cut15_bounds.json",
              "tile_r3": R3/"bounds.json"}
CUSTOM = ("fanout", "full_raised", "physical_ready")


def read(path):
    return json.loads(path.read_text())


def sites(path, height):
    widths = {}
    for line in path.read_text().splitlines():
        if line.startswith("MACRO "):
            name = line.split()[1].removeprefix("sky130_fd_sc_hd__")
        if line.lstrip().startswith("SIZE "):
            w, h = map(float, line.split()[1:4:2])
            if h == height:
                widths[name] = round(w/.46)
                if abs(w-.46*widths[name]) > 1e-6:
                    raise ValueError(f"Off-grid width for {name}")
    return widths


def capture(path, widths, double):
    """Recount the DEF independently and check every occupied site once."""
    text = path.read_text()
    head, body = text.split("\nCOMPONENTS ")
    if "UNITS DISTANCE MICRONS 1000 ;" not in head:
        raise ValueError("Expected nm coordinates")
    rows = re.findall(r"^ROW \S+ \S+ (\d+) (\d+) \w+ DO (\d+) BY 1 STEP 460 0 ;", head, re.M)
    x0, y0, length = map(int, rows[0])
    height = 5440 if double else 2720
    for i, row in enumerate(rows):
        if tuple(map(int, row)) != (x0, y0+i*height, length):
            raise ValueError("Irregular placement rows")
    total, *lines = body.split("\nEND COMPONENTS")[0].splitlines()
    counts = Counter()
    occupied = set()
    for line in lines:
        parts = line.split()
        master = parts[2].removeprefix("sky130_fd_sc_hd__")
        x, y = map(int, parts[-5:-3])
        col, dx = divmod(x-x0, 460)
        row, dy = divmod(y-y0, height)
        if dx or dy or not (0 <= row < len(rows) and 0 <= col <= length-widths[master]):
            raise ValueError(f"Invalid placement {line}")
        occupied.update((row, j) for j in range(col, col+widths[master]))
        counts[master] += 1
    if int(total.split()[0]) != len(lines) or len(occupied) != sum(widths[k]*n for k,n in counts.items()):
        raise ValueError("Missing or overlapping cell")
    return dict(counts=counts, rows=len(rows), sites_per_row=length, def_sha256=digest(path))


def measure():
    lef = Path(os.environ["SKY130HD"])/"sky130hd_std_cell.lef"
    if digest(lef) != HD["sha256"][lef.name]:
        raise ValueError("HD platform changed")
    hd = sites(lef, 2.72)
    records = {}
    for name in REFERENCES:
        path, = (PHYSICAL/"build/trials"/name/"route").glob("*/routed.def")
        record = capture(path, hd, False)
        netlist = path.with_name("routed.v")
        logic = Counter(re.findall(r"^\s*sky130_fd_sc_hd__(\w+)\s", netlist.read_text(), re.M))
        physical = {k:n for k,n in record["counts"].items() if k.startswith(("fill_", "tapvpwrvgnd_"))}
        if logic + Counter(physical) != record["counts"]:
            raise ValueError("Netlist and DEF differ")
        records[name] = dict(record, netlist_sha256=digest(netlist), physical=physical,
                             extra_sites={k:hd[k] for k in logic if k not in HD["cells"]})
    for name in CUSTOM:
        path = BUILD/"wires"/name
        graph = read(path/"graph.json")
        widths = sites(path/"cells.lef", 5.44)
        record = (dict(counts=graph["counts"]) if name == "physical_ready"
                  else capture(path/"routed.def", widths, True))
        deck = path/"source.spice"
        if record["counts"] != graph["counts"] or digest(deck) != graph["deck_sha256"]:
            raise ValueError("Graph or source mismatch")
        pads = Counter(line.split()[3][:-1] for line in deck.read_text().lower().splitlines()
                       if line.startswith("cpad"))
        records[name] = dict(record, pad_ff=pads, deck_sha256=digest(deck), graph_sha256=digest(path/"graph.json"),
                             expected_um2=graph["cell_area_um2"], wn_um=graph["wn"])
    return records


def area(records):
    refs, designs = {}, {}
    for name, path in REFERENCES.items():
        record, bounds = records[name], read(path)
        logic = Counter(record["counts"]) - Counter(record["physical"])
        widths = {k:v["sites"] for k,v in HD["cells"].items()} | record["extra_sites"]
        prefill = round(SITE*sum(widths[k]*n for k,n in logic.items()), 4)
        if (record["netlist_sha256"] != bounds["sha256"]["routed.v"]
                or bounds["clock"]["skew_ps"] != 20 or bounds["uncertainty_ps"] != 20):
            raise ValueError("Reference timing and netlist differ")
        refs[name] = dict(prefill_um2=prefill, rows_um2=round(record["rows"]*record["sites_per_row"]*SITE, 4),
                          flops=sum(n for k,n in logic.items() if k.startswith("dfxtp_")),
                          guarded_ps={k:v["fastest_ps_by_ppm"]["50000"] for k,v in bounds["corners"].items()})
    if round(refs["tile_r3"]["prefill_um2"]) != read(R3/"layout.json")["area_um2"]:
        raise ValueError("R3 route area changed")
    drawn = {}
    for view in ("layout/raised", "layout/support", "layout/alternate", "layout/boost", "drive/tx", "drive/raised"):
        drawn.update(sites(SURF/(view+".lef"), 5.44))
    estimates = read(HERE/"fanout.json")
    for name in CUSTOM:
        record = records[name]
        base = estimates["fanout"]["tile"] if name == "fanout" else estimates["grouped_tile"]
        counts = record["counts"]
        pad = pad_cost([float(c) for c,n in record["pad_ff"].items() for _ in range(n)])
        slots = sum(n*int(k[3:]) for k,n in counts.items() if k.startswith("pad"))
        other = sum(n*drawn[k] for k,n in counts.items() if not k.startswith("pad"))
        held = round((slots+other)*2*SITE, 4)
        if (held != record["expected_um2"] or round(slots*2*SITE, 4) != pad["double_height_um2"]
                or pad != base["pads"]["tree_pad"]):
            raise ValueError(f"Area or loads disagree for {name}")
        budget = round(held+base["flop_um2"]+base["clock_um2"], 4)
        row = dict(held_um2=held, pad_um2=pad["double_height_um2"], cells_without_pads_um2=round(other*2*SITE, 4),
                   delta_from_estimate_um2=round(held-base["deck_um2"], 4), registered_budget_um2=budget,
                   budget_ratio={k:round(budget/v["prefill_um2"], 6) for k,v in refs.items()})
        if "def_sha256" in record:
            wires = read(SURF/"wires"/(name+".json"))
            core = round(record["rows"]*record["sites_per_row"]*2*SITE, 4)
            if (core != wires["placed_core_area_um2"] or not wires["routed"] or wires["router_violations"]
                    or record["counts"] != wires["counts"] or held != wires["cell_area_um2"]
                    or record["def_sha256"] != wires["sha256"]["routed.def"]
                    or record["graph_sha256"] != wires["sha256"]["graph.json"]
                    or record["deck_sha256"] != wires["deck_sha256"]):
                raise ValueError(f"Route archive disagrees for {name}")
            row.update(rows_um2=core, held_utilization_pct=round(held*100/core, 4),
                       projected_registered_rows_um2=round(core*budget/held, 4))
        designs[name] = row
    return dict(references=refs, designs=designs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true", help="read local DEF, netlists, LEF and SPICE")
    if parser.parse_args().capture:
        records = measure()
        report = dict(records=records, **area(records))
        dest = BUILD/"area/routes.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    else:
        report = read(HERE/"routes.json")
        if area(report.pop("records")) != report:
            raise SystemExit("Area check failed")
    print(json.dumps(report["designs"], indent=2))
