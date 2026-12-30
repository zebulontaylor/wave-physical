"""Apply the FIFO's extracted input loads to a tile, then propagate its output slew."""

import argparse
from decimal import Decimal
import math
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from boundary.run import HERE, ROOT, TOP
from boundary.report import inventory, measure
from screen import CORNERS, PREFIX, check_annotation, digest, dump, run
from trial import fingerprints, read, verify_hashes

TILES = {"tile_r3": "tiledcompact_wave", "compact_cut15": "tiledcompact_pipe"}


def capacitance(text, lib):
    """Return fall and rise pF including five receiver pins and the input route."""
    cell = lib.split('cell ("' + PREFIX + 'edfxtp_1")', 1)[1]
    pin = cell.split('pin ("D")', 1)[1].split("timing (", 1)[0]
    capacitances = [Decimal(re.search(edge + r"_capacitance\s*:\s*([0-9.]+)", pin)[1]) * 5
                    for edge in ("fall", "rise")]
    loads = {}
    for name, entry in re.findall(r"Net (result\[\d+\])\n([^\n]*(?:\n [^\n]*)+)", text):
        def pair(field):
            return sorted(Decimal(x) for x in re.search(field + r" capacitance: ([.\d-]+)", entry)[1].split("-"))
        pins, total = pair("Pin"), pair("Total")
        if ("Number of loads: 5\n" not in entry or sorted(capacitances) != pins
                or len(total) != 2 or name in loads):
            raise ValueError(f"unexpected load report on {name}")
        loads[name] = dict(zip(("fall", "rise"), total if pins == capacitances else reversed(total)))
    if set(loads) != {f"result[{i}]" for i in range(40)}:
        raise ValueError("expected 40 extracted result nets")
    return loads


def arrivals(text, edge):
    symbol = "^" if edge == "rise" else "v"
    rows = {}
    pattern = r"^\s*([.\d]+)\s+([.\d]+)\s+([.\d]+)\s+([v^]) sums\[(\d+)\] \(out\)$"
    for slew, _, time, direction, index in re.findall(pattern, text, re.MULTILINE):
        name = f"result[{index}]"
        if symbol != direction or name in rows:
            raise ValueError(f"unexpected transition at {name}")
        rows[name] = Decimal(slew), Decimal(time)
    if set(rows) != {f"result[{i}]" for i in range(40)}:
        raise ValueError(f"missing {edge} arrival among {len(rows)} pins")
    return rows


def interface(base, tile, source, corner, percent, clocks, groups):
    lib = Path(os.environ["SKY130HD"]).resolve() / (PREFIX + corner + ".lib")
    route = base / "route" / TOP
    loads = capacitance((route / corner / str(percent) / "result_loads.rpt").read_text(), lib.read_text())
    trial = read(source / "trial.json")
    for name in ("routed.v", "routed.spef", lib.name):
        if trial["sha256"][name] != digest(lib if name == lib.name else source / name):
            raise ValueError(f"{tile}: changed {name}")
    folder = base / "interface" / tile
    driver = folder / "tile" / corner / str(percent)
    driver.mkdir(parents=True, exist_ok=True)
    (driver / "loads.tcl").write_text("".join(
        f"set_load -{edge} {value} [get_ports {{{name.replace('result', 'sums')}}}]\n"
        for name, caps in loads.items() for edge, value in caps.items()))
    run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "drive.tcl")],
        driver, "sta.log", TOP=TILES[tile], LIB=str(lib), NETLIST=str(source / "routed.v"),
        PARASITICS=str(source / "routed.spef"), PERCENT=str(percent))
    if "Warning:" in (driver / "sta.log").read_text() or (driver / "limits.rpt").stat().st_size:
        raise ValueError(f"inspect electrical constraints and STA warnings in {driver}")
    check_annotation(driver / "parasitics.rpt")
    wave = {(s, e): arrivals((driver / f"{s}-{e}.rpt").read_text(), e)
            for s in ("min", "max") for e in ("rise", "fall")}
    sink = folder / "boundary" / corner / str(percent)
    sink.mkdir(parents=True, exist_ok=True)
    (sink / "transitions.tcl").write_text("".join(
        f"set_input_transition -{s} -{e} {value} [get_ports {{{name}}}]\n"
        for (s, e), data in wave.items() for name, (value, _) in data.items()))
    row = measure(route, lib, percent, clocks, groups, loaded=sink)
    results = {}
    for name, caps in loads.items():
        slew = [d[name][0] * 1000 for d in wave.values()]
        times = [d[name][1] * 1000 for d in wave.values()]
        results[name] = dict(early_ps=math.floor(min(times)), late_ps=math.ceil(max(times)),
                             min_load_ff=float(min(caps.values()) * 1000),
                             max_load_ff=float(max(caps.values()) * 1000),
                             min_slew_ps=float(min(slew)), max_slew_ps=float(max(slew)),
                             **row["inputs"][name])
    return results


def main(base, trials):
    route = base / "route" / TOP
    boundary = read(base / "results.json")
    verify_hashes([base / TOP / "mapped.json", route / "routed.v", route / "routed.spef",
                   HERE / "measure.tcl"], boundary["sha256"])
    clocks, groups = inventory(read(base / TOP / "mapped.json")["modules"][TOP])
    result = {}
    sources = {}
    for tile in TILES:
        result[tile] = {}
        source = trials[tile].resolve() / "route" / TILES[tile]
        sources[tile] = fingerprints([source / name for name in ("routed.v", "routed.spef")])
        for corner in CORNERS:
            key = corner[:2]
            result[tile][key] = {}
            for percent in (0, 5):
                pins = interface(base, tile, source, corner, percent, clocks, groups)
                result[tile][key][str(percent)] = pins
                print(tile, key, percent, "hold", min(p["early_ps"]-p["hold_ps"] for p in pins.values()),
                      "setup floor", max(p["late_ps"]+p["setup_ps"] for p in pins.values()), flush=True)
    dump(base / "interface.json", result)
    sources["boundary"] = fingerprints([base / "results.json", base / "interface.json",
                                         HERE / "drive.tcl", HERE / "interface.py"])
    dump(base / "interface_sources.json", sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boundary", type=Path)
    for name in TILES:
        parser.add_argument("--" + name.replace("_", "-"), type=Path,
                            default=ROOT / "build/trials" / name)
    args = parser.parse_args()
    main(args.boundary.resolve(), {name: getattr(args, name) for name in TILES})
