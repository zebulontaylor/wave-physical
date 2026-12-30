"""Apply alternative boundary costs to the same held-input cell inventory."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.estimate import HD, SITE, digest, hd_cost
from surfing.area.fanout import load
from surfing.area.routes import sites
from surfing.compact import launch

# The transparent-low latch is absent from the registered reference circuits.
LATCH_SITES = 12


def check_latch(path):
    lef, lib = path/"sky130hd_std_cell.lef", path/"sky130hd_tt.lib"
    for view in lef, lib:
        if digest(view) != HD["sha256"][view.name]:
            raise ValueError("Expected the reference SKY130 HD platform")
    cell = lib.read_text().split('cell ("sky130_fd_sc_hd__dlxtn_1")')[1].split("cell (")[0]
    area = re.search(r"\barea\s*:\s*(\S+);", cell)
    if sites(lef, 2.72)["dlxtn_1"] != LATCH_SITES or float(area[1]) != round(LATCH_SITES*SITE, 6):
        raise ValueError("Latch LEF and Liberty areas must match the saved width")


def budgets():
    base = load("area/results.json")["registered_tile"]
    clock = base["boundary_clock"]["area_um2"]
    common = base["boundary_flops"]["area_um2"] + clock
    root = hd_cost({"clkdlybuf4s25_1":4, "clkbuf_4":4})
    if root != base["root_drivers"]:
        raise ValueError("Changed synchronous clock path")
    # Count the explicit launch path. Retain the full clock allowance for capture.
    core = launch.circuit("cut2", 480)
    path = launch.interface(core, group=8)
    def instances(deck):
        return Counter(line.split()[-1] for line in deck.splitlines() if line.startswith("X"))
    added = instances(path["deck"]) - instances(core["deck"])
    if added != {"dlxtn_1":64, "clkbuf_4":12}:
        raise ValueError("The launch circuit no longer matches the area comparison")
    launches = added.pop("dlxtn_1")*LATCH_SITES*SITE + hd_cost(added)["area_um2"]
    captures = hd_cost({"dfxtp_1":40})["area_um2"]
    return dict(common=round(common, 6), buffered=round(common+root["area_um2"], 6),
                latched=round(launches+captures+clock, 6))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-hd", action="store_true", help="check the latch against SKY130HD")
    if parser.parse_args().check_hd:
        check_latch(Path(os.environ["SKY130HD"]))
    costs = budgets()
    rows = load("area/dense.json")["designs"]
    totals = {k:{label:round(r["deck_um2"]+cost, 6) for label,cost in costs.items()}
              for k,r in rows.items()}
    print(json.dumps(dict(boundary_um2=costs, total_um2=totals), indent=2))
