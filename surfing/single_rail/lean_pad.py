r"""Reassign delay cells and symmetric input pins on a routed two-bank dot.

Run from wave-physical. Each sink names an instance and input pin. A swap
uses AB for a two-input gate or A or B for a pair of inputs on a carry gate.
The new mapping needs its own route and pulse schedule.

python3 -B -m surfing.single_rail.lean_pad lean2 edited \
    --remove l0_36/D --add l0_173/D --compress l0_34/D l0_265/D --swap g236/AB
"""

import argparse
from pathlib import Path
import shutil

from . import balance, map as mapper, retime
from .evidence import inventory
from .route import OPENROAD, write_json
from ..compile_dot.fast_dot import read
from ..wires.report import digest


def unpad(design):
    """Reconnect each load to its driver and return its original delay chain."""
    wires = {}
    cells = []
    loads = {}
    for cell in design["cells"]:
        pins = cell["pins"]
        if cell["type"] in mapper.DELAYS:
            driver, chain = wires.get(pins["A"], (pins["A"], []))
            wires[pins["X"]] = driver, chain + [mapper.PREFIX + cell["type"]]
        else:
            for pin, net in pins.items():
                if net in wires:
                    pins[pin], loads[cell["name"] + "/" + pin] = wires[net]
            cells.append(cell)
    design["cells"] = cells
    return loads


def swap(design, pins):
    """Swap only inputs that are interchangeable in the cell's Boolean function."""
    cells = {cell["name"]: cell for cell in design["cells"]}
    for name, pair in pins:
        cell = cells[name]
        if cell["type"] in {"a22oi_1", "o22ai_1"}:
            if pair not in ("A", "B"):
                raise ValueError(f"expected a pair on {name}")
            a, b = pair + "1", pair + "2"
        elif cell["type"] in {"xor2_1", "xnor2_1", "and2_1", "nand2_1", "nor2_1"} and pair == "AB":
            a, b = "A", "B"
        else:
            raise ValueError(f"invalid pin swap on {name}")
        wiring = cell["pins"]
        wiring[a], wiring[b] = wiring[b], wiring[a]


def revise(design, original, *, remove, add, compress, swaps):
    """Apply pin swaps before delays so each delay stays on its named load."""
    actual = unpad(design)
    loads = {}
    for edit in original["edits"]:
        loads.setdefault(edit["sink"], []).extend([edit["cell"]] * edit["count"])
    if loads != actual:
        raise ValueError("delay plan does not match the routed loads")
    retime.check_sinks(design, [*remove, *compress, *add])
    swap(design, swaps)
    for sink in remove:
        if sink not in loads:
            raise ValueError(f"no delay on {sink}")
        loads.pop(sink)
    for sink in compress:
        if loads.get(sink) != [mapper.PREFIX + "clkdlybuf4s25_1"] * 2:
            raise ValueError(f"expected two short delays on {sink}")
        loads[sink] = [mapper.PREFIX + "dlygate4sd3_1"]
    for sink in add:
        loads.setdefault(sink, []).append(mapper.PREFIX + "clkdlybuf4s25_1")
    return [dict(sink=sink, cell=cell, count=1)
            for sink, chain in loads.items() for cell in chain]


def remap(source, out, liberty, *, remove, add, compress, swaps):
    route, _ = inventory(source)
    design = read(source / "design.json")
    original = read(source / "balance.json")
    if (len(design["banks"]) != 2 or digest(liberty) != design["sha256"][mapper.TT]
            or digest(mapper.RTL) != design["sha256"][mapper.RTL.name]):
        raise ValueError("expected a two-bank design with its original TT library and RTL")
    edits = revise(design, original, remove=remove, add=add, compress=compress, swaps=swaps)
    before = retime.timing(design, original, liberty)
    balance.insert(design, edits)
    after = retime.timing(design, original, liberty)
    stages = [dict(stage=i, before=before[i], after=after[i]) for i in range(2)]
    out.mkdir(parents=True, exist_ok=False)
    for filename in ("small.lib", "source.v"):
        shutil.copyfile(source / filename, out / filename)
    mapper.emit(out, design)
    mapper.prove(out, design, liberty)
    design["sha256"]["mapped.v"] = digest(out / "mapped.v")
    report = dict(base_sha256=route["sha256"]["mapped.v"], mapped_sha256=design["sha256"]["mapped.v"],
                  edits=edits, stages=stages, load_ff=original["load_ff"],
                  skip_first=original["skip_first"], pin_swaps=swaps)
    report["delay_area_um2"] = balance.delay_area(report)
    write_json(out / "design.json", design)
    write_json(out / "balance.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=OPENROAD / "test/sky130hd" / mapper.TT)
    parser.add_argument("--remove", nargs="+", default=[], help="remove all delays at these sinks")
    parser.add_argument("--add", nargs="+", default=[], help="append one clkdlybuf4s25_1 at each sink")
    parser.add_argument("--compress", nargs="+", default=[],
                        help="replace two clkdlybuf4s25_1 cells at each sink with one dlygate4sd3_1")
    parser.add_argument("--swap", nargs="+", default=[], metavar="GATE/PAIR",
                        help="swap inputs on the selected symmetric pair")
    args = parser.parse_args()
    report = remap(args.source, args.out, args.liberty, remove=args.remove, add=args.add,
                   compress=args.compress, swaps=[item.split("/") for item in args.swap])
    print(report["stages"], report["delay_area_um2"])


if __name__ == "__main__":
    main()
