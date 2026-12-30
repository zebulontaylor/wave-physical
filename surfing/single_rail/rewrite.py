"""Try equivalent carry and parity implementations on a mapped dot product.

Run from wave-physical with the original TT library and a fresh destination.

python3 -B -m surfing.single_rail.rewrite carry5 trial g153=split g262=lookahead

Use shared for the sum's parity term, split for a dedicated carry term,
or lookahead to bypass the previous carry. The latter costs extra gates.
The reported spreads use ideal wires. Route the new mapping before fitting
the pulse schedule.
"""

import argparse
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from graphlib import TopologicalSorter
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import balance, lean_pad, map as mapper, retime, route, sizes


def kind(cell):
    return sizes.BASE.get(cell["type"], cell["type"])


def output(cell):
    return cell["pins"][mapper.output_pin(kind(cell))]


def inputs(cell):
    pin = mapper.output_pin(kind(cell))
    return tuple(net for name, net in cell["pins"].items() if name != pin)


def replace(cell, master, pins):
    net = output(cell)
    cell.update(type=master, pins={**pins, mapper.output_pin(master): net})


def invert(cell):
    master = {"xor2_1": "xnor2_1", "xnor2_1": "xor2_1",
              "and2_1": "nand2_1", "nand2_1": "and2_1"}[kind(cell)]
    replace(cell, master, {pin: cell["pins"][pin] for pin in ("A", "B")})


@dataclass
class Adder:
    carry: dict
    pair: dict
    total: dict
    operands: tuple
    helpers: tuple
    products: tuple


class Circuit:
    def __init__(self, design):
        if any(kind(cell) in mapper.DELAYS for cell in design["cells"]):
            raise ValueError("remove branch delays before rewriting carries")
        self.cells = {cell["name"]: cell for cell in design["cells"]}
        self.driver = {output(cell): cell for cell in self.cells.values()}
        self.loads = defaultdict(set)
        for name, cell in self.cells.items():
            for net in inputs(cell):
                self.loads[net].add(name)

    def term(self, net, positive, user):
        """Match either a shared parity or a dedicated term with no other loads."""
        cell = self.driver.get(net)
        if not cell:
            return None
        parity = "xor2_1" if positive else "xnor2_1"
        if kind(cell) == parity:
            return inputs(cell), ()
        if self.loads[net] != {user}:
            return None
        if not positive and kind(cell) == "and2_1":
            return inputs(cell), (cell,)
        if positive and kind(cell) == "inv_1":
            src, = inputs(cell)
            gate = self.driver.get(src)
            if gate and kind(gate) == "nor2_1" and self.loads[src] == {cell["name"]}:
                return inputs(gate), (gate, cell)
        return None

    def match(self, carry):
        """Find an inverted majority with its two parity gates in the same bank."""
        pins = carry["pins"]
        positive = kind(carry) == "a22oi_1"
        for first, second in (("A", "B"), ("B", "A")):
            a, b = pins[first + "1"], pins[first + "2"]
            match = self.match_pair(carry, a, b, pins[second + "1"], pins[second + "2"], positive)
            if match:
                return match
        return None

    def match_pair(self, carry, a, b, p, q, positive):
        name = carry["name"]
        if a == b:
            generate = self.driver.get(a)
            if not generate or kind(generate) != "and2_1" or self.loads[a] != {name}:
                return None
            a, b = inputs(generate)
            helpers = (generate,)
        else:
            helpers = ()
        for prop, c in ((p, q), (q, p)):
            term = self.term(prop, positive, name)
            if not term or set(term[0]) != {a, b}:
                continue
            for pair_name in sorted(self.loads[a] & self.loads[b]):
                pair = self.cells[pair_name]
                if kind(pair) not in ("xor2_1", "xnor2_1"):
                    continue
                sums = self.loads[output(pair)] - {name}
                if len(sums) != 1:
                    continue
                total = self.cells[next(iter(sums))]
                if (kind(total) not in ("xor2_1", "xnor2_1")
                        or set(inputs(total)) != {output(pair), c}
                        or pair["stage"] != carry["stage"] or total["stage"] != carry["stage"]
                        or (not term[1] and prop != output(pair))):
                    continue
                products = tuple(self.driver.get(net) for net in (a, b, c))
                if not all(cell and kind(cell) in ("and2_1", "nand2_1")
                           and self.loads[net] == {name, user}
                           for cell, net, user in zip(products, (a, b, c),
                                                      (pair_name, pair_name, total["name"]))):
                    products = ()
                return Adder(carry, pair, total, (a, b, c), helpers + term[1], products)
        return None

    def preceding(self, adder):
        """Match two consecutive carries without crossing a relay."""
        previous = self.driver.get(adder.operands[2])
        if (kind(adder.carry) == "o22ai_1" and previous and kind(previous) == "a22oi_1"
                and previous["stage"] == adder.carry["stage"]):
            return self.match(previous)
        return None

    def options(self, carry):
        if kind(carry) not in ("a22oi_1", "o22ai_1"):
            return ()
        options = ["stack", "prop"]
        adder = self.match(carry)
        if not adder:
            return tuple(options)
        options.extend(["shared", "split", "shared_swap", "split_swap", "flip", "majority"])
        if kind(carry) == "a22oi_1":
            options.extend(["generate", "dual"])
        if adder.products:
            options.append("majority_neg")
        options.extend(["swap_a", "swap_b"])
        if self.preceding(adder):
            options.append("lookahead")
        return tuple(options)


def choices(design):
    """Return legal edits by carry gate name on an unpadded graph."""
    circuit = Circuit(design)
    return {name: options for name, cell in circuit.cells.items()
            if (options := circuit.options(cell))}


def replace_carry(circuit, carry, option):
    pins = carry["pins"]
    if option == "stack":
        pins.update(A1=pins["B1"], A2=pins["B2"], B1=pins["A1"], B2=pins["A2"])
        return
    if option == "prop":
        pins["B1"], pins["B2"] = pins["B2"], pins["B1"]
        return

    adder = circuit.match(carry)
    a, b, c = adder.operands
    pair, total = adder.pair, adder.total
    serial = max((int(name[1:]) for name in circuit.cells if name.startswith("g") and name[1:].isdigit()),
                 default=0)
    for cell in adder.helpers:
        del circuit.cells[cell["name"]]

    def gate(master, **connections):
        nonlocal serial
        serial += 1
        name, net = f"g{serial}", f"n{serial}"
        circuit.cells[name] = dict(name=name, type=master, stage=carry["stage"],
                                   pins={**connections, mapper.output_pin(master): net})
        return net

    if option == "lookahead":
        # The first carry is !((x & y) | ((x | y) & cin)). Substitute it
        # into the second majority. If a and b are both low the result is
        # high, if both are high it is low, otherwise it follows the
        # uninverted first majority. Keep the first carry for the sum.
        previous = circuit.preceding(adder)
        x, y, cin = previous.operands
        propagate = next((output(cell) for cell in previous.helpers if kind(cell) == "inv_1"), None)
        if propagate is None:
            propagate = gate("inv_1", A=gate("nor2_1", A=x, B=y))
        permit = gate("nand2_1", A=a, B=b)
        direct = gate("nor2_1", A=a, B=b)
        generate = gate("and2_1", A=x, B=y)
        not_generate = gate("a22oi_1", A1=direct, A2=direct, B1=permit, B2=generate)
        group = gate("and2_1", A=permit, B=propagate)
        not_propagate = gate("nand2_1", A=group, B=cin)
        replace(carry, "nand2_1", dict(A=not_generate, B=not_propagate))
        return

    if option in ("majority", "majority_neg"):
        if option == "majority_neg":
            # Complement all three sources. Majority then produces the
            # inverted carry directly, and only the sum needs correction.
            for product in adder.products:
                invert(product)
            invert(total)
            replace(carry, "maj3_1", dict(A=a, B=b, C=c))
        else:
            majority = gate("maj3_1", A=a, B=b, C=c)
            replace(carry, "inv_1", dict(A=majority))
        return

    if option in ("swap_a", "swap_b"):
        # Put a late operand on the final XOR and the direct carry input.
        a, b, c = (c, b, a) if option == "swap_a" else (a, c, b)
        pair["pins"].update(A=a, B=b)
        total["pins"].update(A=output(pair), B=c)
    positive = kind(carry) == "a22oi_1"
    parity = "xor2_1" if positive else "xnor2_1"
    if (kind(pair) != parity) != (option == "flip"):
        invert(pair)
        invert(total)
    prop = output(pair)
    if option in ("split", "split_swap", "dual", "flip"):
        # A22OI ignores propagate when both inputs are high. O22AI
        # ignores it when both are low. Use OR or AND on the other rows.
        if positive:
            prop = gate("inv_1", A=gate("nor2_1", A=a, B=b))
        else:
            prop = gate("and2_1", A=a, B=b)
    if option in ("generate", "dual"):
        a = b = gate("and2_1", A=a, B=b)
    if option.endswith("_swap"):
        prop, c = c, prop
    pins.update(A1=a, A2=b, B1=prop, B2=c)


def order(design, cells):
    """Refresh the combinational depths and keep each driver before its loads."""
    drivers = {output(c): c["name"] for c in cells.values()}
    deps = {name: [drivers[n] for n in inputs(c) if n in drivers] for name, c in cells.items()}
    levels = {}
    design["cells"] = []
    for name in TopologicalSorter(deps).static_order():
        cell = cells[name]
        design["cells"].append(cell)
        levels[name] = 0
        if name.startswith("g") and kind(cell) not in mapper.DELAYS:
            levels[name] = 1 + max((levels[src] for src in deps[name]), default=0)
    for index, bank in enumerate(design["banks"]):
        bank["depth"] = max(levels[c["name"]] for c in cells.values() if c["stage"] == index)
    design["depth_limit"] = max(bank["depth"] for bank in design["banks"])


def apply(design, edits):
    """Rewrite an unpadded design, preserving the cut and relay trees.

    Remove delays with lean_pad.unpad first. Reattach each chain to its
    original sink and refresh the mapped hash when emitting the new design.
    """
    result = deepcopy(design)
    for name, option in edits.items():
        circuit = Circuit(result)
        carry = circuit.cells.get(name)
        if not carry or option not in circuit.options(carry):
            raise ValueError(f"invalid carry rewrite {name}={option}")
        replace_carry(circuit, carry, option)
        order(result, circuit.cells)
    return result


def build(source, out, liberty, edits):
    """Time both banks at TT and prove the emitted logic before publishing it."""
    design = json.loads((source / "design.json").read_text())
    report = json.loads((source / "balance.json").read_text())
    hashes = {path.name: retime.digest(path) for path in (mapper.RTL, liberty, source / "mapped.v")}
    controls = design["phases"] + design["evaluates"]
    mapped = mapper.verilog("dot4_sr", design["inputs"] + controls, design["outputs"], design["cells"])
    if (liberty.name != mapper.TT or hashes != design["sha256"]
            or hashes["mapped.v"] != report["mapped_sha256"]
            or mapped != (source / "mapped.v").read_text()):
        raise ValueError("expected the original TT library, RTL and mapped netlist")
    pads = lean_pad.revise(design, report, remove=[], add=[], compress=[], swaps=[])
    design = apply(design, edits)
    retime.check_sinks(design, {edit["sink"] for edit in pads})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("source.v", "small.lib"):
            shutil.copyfile(source / name, work / name)
        mapper.emit(work, design)
        base_hash = retime.digest(work / "mapped.v")
        before = retime.timing(design, report, liberty)
        balance.insert(design, pads)
        after = retime.timing(design, report, liberty)
        mapper.emit(work, design)
        mapper.prove(work, design, liberty)
        stages = [dict(stage=i, before=a, after=b, target_ps=b["spread_ps"])
                  for i, (a, b) in enumerate(zip(before, after, strict=True))]
        report = dict(source_sha256=hashes["mapped.v"], base_sha256=base_hash, edits=pads,
                      rewrite=edits, stages=stages, load_ff=report["load_ff"], skip_first=False,
                      delay_area_um2=balance.delay_area(dict(edits=pads)))
        hashes["mapped.v"] = retime.digest(work / "mapped.v")
        design["sha256"] = hashes
        report["mapped_sha256"] = hashes["mapped.v"]
        route.write_json(work / "design.json", design)
        route.write_json(work / "balance.json", report)
        shutil.copytree(work, out)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("edits", nargs="+", metavar="CARRY=OPTION")
    parser.add_argument("--liberty", type=Path,
                        default=Path(os.environ.get("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    args = parser.parse_args()
    edits = dict(item.split("=") for item in args.edits)
    print(json.dumps(build(args.source, args.out, args.liberty, edits), indent=2))


if __name__ == "__main__":
    main()
