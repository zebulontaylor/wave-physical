"""Shorten product paths and reduce E fanout on the split carry dot.

Run from wave-physical to create a new mapping in rapid.

mkdir split
tar xf surfing/single_rail/evidence/carry5.tar.xz -C split
python3 -B -m surfing.single_rail.rapid split rapid

Use --lookahead for the grouped output carry or --short-carry to speed
up the partial-product paths to g172 while retaining the original output carry.
Route the new mapping before fitting a pulse schedule.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import balance, evidence, lean_leaf, lean_pad, map as mapper, retime, route


SOURCE = "fce8a0f2cae11547eb02b60843fb13ba18c20715a7aafc7c78b50d32a4fa0f45"
MAJORITY = (61, 67, 117, 137, 143)
SWAPS = (("g120", "AB"), ("g125", "B"), ("g201", "B"), ("g230", "AB"),
         ("g262", "B"), ("g207", "AB"), ("g204", "AB"))
FIRST_E = ((171, 172, 237, 259, 272), (260, 265, 267, 268), (34, 35, 36, 37, 169))
FIRST_FAST = (34, 35, 36, 37, 169, 172, 272)
OUTPUT_E = ((38, 39, 40, 41), (34, 35, 36, 37))
LOOKAHEAD = {"g219": "majority_neg", "g262": "lookahead", "g125": "split", "g171": "split_swap"}
SHORT_CARRY = {"g219": "majority_neg", "g171": "split_swap", "g107": "split", "g125": "flip"}


def invert_product(cell):
    pins = cell["pins"]
    if cell["type"] != "and2_1":
        raise ValueError(f"expected an AND product at {cell['name']}")
    pins["Y"] = pins.pop("X")
    cell["type"] = "nand2_1"


def products(design):
    """Drive the sum and carry in parallel from active-low products."""
    cells = {c["name"]: c for c in design["cells"]}
    for number in MAJORITY:
        carry = cells[f"g{number}"]
        a, b, pair, third = (carry["pins"][pin] for pin in ("A1", "A2", "B1", "B2"))
        total, = [c for c in design["cells"] if c["type"] == "xor2_1"
                  and {c["pins"]["A"], c["pins"]["B"]} == {pair, third}]
        for net in (a, b, third):
            invert_product(cells["g" + net[1:]])
        # Inverting all three products complements majority and parity.
        # The carry was already active low. XNOR restores the original sum.
        total["type"] = "xnor2_1"
        total["pins"]["Y"] = total["pins"].pop("X")
        carry.update(type="maj3_1", pins=dict(A=a, B=b, C=third, X=f"n{number}"))

    # Inverting both inputs preserves g207's XOR. Put the extra inversion
    # on the shorter carry path through g206, away from g236's sum path.
    for name in ("g204", "g205"):
        invert_product(cells[name])
    carry = cells["g206"]
    index = design["cells"].index(carry)
    design["cells"].insert(index, dict(name="g276", stage=0, type="nor2_1",
                                       pins=dict(A="n204", B="n205", Y="n276")))
    carry.update(type="inv_1", pins=dict(A="n276", Y="n206"))


def branches(design):
    """Distribute E locally and keep one extra buffer for each late group."""
    data, banks = lean_leaf._groups(design)
    clocks = []

    def branch(i, name, source, net):
        clocks.append(dict(name=name, type=mapper.BUFFER, stage=i, pins=dict(A=source, X=net)))
        return net

    for i, (groups, late) in enumerate(((FIRST_E, (236,)), (OUTPUT_E, (42, 43)))):
        relays = banks[i]
        members = [n for group in (*groups, late) for n in group]
        if sorted(members) != sorted(relays):
            raise ValueError("expected the split carry cut")
        fast = branch(i, f"clk{i}", design["phases"][i], f"root{i}")
        if i == 0:
            other = branch(i, "buf0_1", design["phases"][0], "leaf0_1")
        for n, relay in relays.items():
            relay["pins"]["FAST"] = other if i == 0 and n not in FIRST_FAST else fast
        root = design["evaluates"][i]
        for j, group in enumerate(groups):
            name = f"ebuf{i}_{j}" if j else f"eclk{i}"
            net = f"eleaf{i}_{j}" if j else f"eroot{i}"
            branch(i, name, root, net)
            for n in group:
                relays[n]["pins"]["E"] = net
        delayed = branch(i, f"elate{i}", f"eroot{i}", f"elast{i}")
        for n in late:
            relays[n]["pins"]["E"] = delayed
    design["cells"] = clocks + data


def revise(design, report, *, lookahead=False, short_carry=False):
    """Replace the gates and clocks in place and return delays for balance.insert."""
    if lookahead and short_carry:
        raise ValueError("choose one carry implementation")
    # Keep n93's shared XOR fast and delay only its shortcut into the carry.
    add = ["g105/A1"]
    if lookahead or short_carry:
        # Delay the next word on the shortened path from g219 through g250.
        add.append("g250/B")
    if short_carry:
        # The two inputs to g172 arrive through g173 and g125. Slow down
        # the short path into g173 while shortening the carry through g125.
        add.append("g173/B")
    edits = lean_pad.revise(design, report, remove=["l1_39/D"], add=add,
                            swaps=SWAPS, compress=[])
    for edit in edits:
        if edit["sink"] == "l0_35/D":
            edit["cell"] = mapper.PREFIX + "dlygate4sd3_1"
    products(design)
    branches(design)
    if lookahead or short_carry:
        from . import rewrite
        design.update(rewrite.apply(design, SHORT_CARRY if short_carry else LOOKAHEAD))
        if short_carry:
            # g61 drives both the parity and carry inputs of the next adder.
            majority, = [c for c in design["cells"] if c["name"] == "g61"]
            majority["type"] = "maj3_2"
        retime.check_sinks(design, (edit["sink"] for edit in edits))
        return edits
    # Recompute unpadded bank depths after the extra inverter on g206.
    for i, bank in enumerate(design["banks"]):
        depth = {}
        for cell in design["cells"]:
            if cell["stage"] != i or not cell["name"].startswith("g"):
                continue
            out = mapper.output_pin(cell["type"])
            depth[cell["pins"][out]] = 1 + max(
                depth.get(net, 0) for pin, net in cell["pins"].items() if pin != out)
        bank["depth"] = max(depth.values())
    design["depth_limit"] = max(b["depth"] for b in design["banks"])
    return edits


def build(source, out, liberty, *, lookahead=False, short_carry=False):
    """Validate the split carry route and publish only an equivalent mapping."""
    if out.exists():
        raise FileExistsError(out)
    evidence.inventory(source)
    design = json.loads((source / "design.json").read_text())
    report = json.loads((source / "balance.json").read_text())
    if (liberty.name != mapper.TT or design["sha256"] != {
            mapper.RTL.name: retime.digest(mapper.RTL), mapper.TT: retime.digest(liberty),
            "mapped.v": SOURCE}):
        raise ValueError("expected the split carry mapping with its original TT library and RTL")
    edits = revise(design, report, lookahead=lookahead, short_carry=short_carry)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copyfile(source / "source.v", work / "source.v")
        if short_carry:
            from . import sizes
            sizes.write_library(work, liberty)
        else:
            shutil.copyfile(source / "small.lib", work / "small.lib")
        mapper.emit(work, design)
        base = retime.digest(work / "mapped.v")
        before = retime.timing(design, report, liberty)
        balance.insert(design, edits)
        after = retime.timing(design, report, liberty)
        mapper.emit(work, design)
        mapper.prove(work, design, liberty)
        mapped = retime.digest(work / "mapped.v")
        design["sha256"]["mapped.v"] = mapped
        stages = [dict(stage=i, before=a, after=b, target_ps=b["spread_ps"])
                  for i, (a, b) in enumerate(zip(before, after, strict=True))]
        report.pop("cell", None)
        report.update(source_sha256=SOURCE, base_sha256=base, mapped_sha256=mapped,
                      edits=edits, stages=stages, majority_carries=MAJORITY, pin_swaps=SWAPS,
                      inverted_pair=[204, 205], clock_rewire=dict(
                          direct0=FIRST_E, direct1=OUTPUT_E, fast_a=FIRST_FAST,
                          late0=[236], late1=[42, 43]))
        report["delay_area_um2"] = balance.delay_area(report)
        if lookahead or short_carry:
            report.update(rewrite=SHORT_CARRY if short_carry else LOOKAHEAD,
                          majority_carries=[*MAJORITY, 219])
        if short_carry:
            report["resize"] = {"g61": "maj3_2"}
        route.write_json(work / "design.json", design)
        route.write_json(work / "balance.json", report)
        shutil.copytree(work, out)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    carry = parser.add_mutually_exclusive_group()
    carry.add_argument("--lookahead", action="store_true",
                       help="group carries at g262 and shorten the paths through g219, g125 and g171")
    carry.add_argument("--short-carry", action="store_true",
                       help="strengthen g61 and split the carries at g107, g125 and g171")
    parser.add_argument("--liberty", type=Path, default=Path(os.getenv(
        "SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    print(json.dumps(build(**vars(parser.parse_args())), indent=2))


if __name__ == "__main__":
    main()
