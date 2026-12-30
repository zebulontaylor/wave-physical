"""Use active-low products and direct majority carries in a compact two-bank dot."""

import argparse
from functools import partial
import json
import os
from pathlib import Path

from . import lean_cut, map as mapper, route


def replace_gates(graph, gates, inputs, *, skip=()):
    """Rewrite full adders whose three products feed only this compressor.

    With inverted products, majority gives the original active-low carry.
    The first XOR still sees two equal polarities. XNOR on the third input
    restores the sum's original polarity.
    """
    carries = []
    primary = set(inputs)
    keep = set(skip)
    for carry, (kind, pins) in gates.items():
        if kind != "a22oi_1":
            continue
        a, b, pair, c = (pins[pin] for pin in ("A1", "A2", "B1", "B2"))
        if any(gates[net][0] != "and2_1" or not set(graph.predecessors(net)) <= primary
               for net in (a, b, c)):
            continue
        if carry in keep:
            keep.remove(carry)
            continue
        pair_kind, pair_pins = gates[pair]
        if pair_kind != "xor2_1" or set(pair_pins.values()) != {a, b}:
            raise ValueError(f"unexpected shared XOR at g{carry}")
        sums = set(graph.successors(pair)) - {carry}
        if len(sums) != 1:
            raise ValueError(f"unexpected sum fanout at g{carry}")
        total, = sums
        total_kind, total_pins = gates[total]
        if (total_kind != "xor2_1" or set(total_pins.values()) != {pair, c}
                or set(graph.successors(a)) != {pair, carry}
                or set(graph.successors(b)) != {pair, carry}
                or set(graph.successors(c)) != {total, carry}):
            raise ValueError(f"unexpected product fanout at g{carry}")
        for net in (a, b, c):
            gates[net] = ("nand2_1", gates[net][1])
        gates[total] = ("xnor2_1", gates[total][1])
        gates[carry] = ("maj3_1", dict(A=a, B=b, C=c))
        graph.remove_edge(pair, carry)
        carries.append(carry)
    if keep:
        raise ValueError(f"unknown three-product carries {sorted(keep)}")
    if not carries:
        raise ValueError("expected at least one three-product compressor")
    return dict(majority_carries=sorted(carries))


def build(source, out, liberty, *, skip=(), advance=(), swap=(), add=(), remove=()):
    """Recreate the compact graph, apply the edits and prove the new netlist."""
    return lean_cut.build(source, out, liberty, advance=advance, swap=swap, add=add, remove=remove,
                          rewrite=partial(replace_gates, skip=skip))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path,
                        default=Path(os.environ.get("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    parser.add_argument("--skip", type=int, nargs="+", default=[], help="carry gate numbers to keep")
    parser.add_argument("--advance", type=int, nargs="+", default=[], help="gate numbers to move to bank 0")
    parser.add_argument("--swap", nargs="+", default=[], help="symmetric inputs such as g239/B1/B2")
    parser.add_argument("--add", nargs="+", default=[], help="delay sinks such as l0_173/D")
    parser.add_argument("--remove", nargs="+", default=[], help="delay sinks to shorten by one cell")
    args = parser.parse_args()
    print(json.dumps(build(**vars(args)), indent=2))


if __name__ == "__main__":
    main()

