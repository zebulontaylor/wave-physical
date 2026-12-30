"""Build the three-bank dot with independent carry terms at the middle cut.

Run from wave-physical with a fresh output directory.

python3 -B -m surfing.single_rail.lean_three build/three
"""

import argparse
from pathlib import Path

import networkx as nx

from . import balance, compact, map as mapper, retime, route, screen


# The first boundary ends after the partial-product reduction. The middle
# bank computes carries 174 and 239, leaving two carry steps before sum8.
FIRST = (34, 35, 36, 107, 119, 122, 124, 157, 170, 173, 201, 203, 230, 231,
         232, 234, 256, 265, 267, 268)
MIDDLE = (34, 35, 36, 37, 38, 174, 237, 238, 239, 259, 260, 265, 267, 268)

# Delay short input paths, direct relay bypasses and early branches of sum9.
PADS = (
    "l0_34/D", "l0_35/D", "l0_265/D", "l0_124/D", "l0_157/D", "l0_203/D", "l0_232/D",
    "l1_34/D", "l1_35/D", "l1_36/D", "l1_265/D", "l1_267/D", "l1_268/D",
    "l1_237/D", "l1_259/D", "l1_260/D", "l1_37/D",
    "l2_34/D", "l2_35/D", "l2_36/D", "l2_37/D", "l2_38/D", "l2_39/D", "l2_40/D",
    "g43/A1", "g43/A2",
)


def cut(graph, outputs):
    """Assign each gate to the first bank whose outputs depend on it."""
    assignment = dict.fromkeys(graph, 2)
    for stage, frontier in ((1, MIDDLE), (0, FIRST)):
        for net in frontier:
            assignment[net] = stage
            for source in nx.ancestors(graph, net):
                assignment[source] = stage
    for stage, frontier in enumerate((FIRST, MIDDLE)):
        crossing = {net for net, bank in assignment.items() if bank <= stage and (
            net in outputs or any(assignment[dst] > stage for dst in graph.successors(net)))}
        if crossing != set(frontier):
            raise ValueError(f"unexpected live nets at boundary {stage}")
    return assignment


def factor_carry(graph, gates, carry):
    """In (a | b) & ((a XNOR b) | c), use a & b in place of the XNOR."""
    kind, pins = gates[carry]
    pair = pins["B1"]
    a, b = pins["A1"], pins["A2"]
    if kind != "o22ai_1" or gates[pair] != ("xnor2_1", dict(A=a, B=b)):
        raise ValueError(f"unexpected carry inputs at g{carry}")
    term = max(graph) + 1
    gates[term] = ("and2_1", dict(A=a, B=b))
    graph.remove_edge(pair, carry)
    graph.add_edges_from(((a, term), (b, term), (term, carry)))
    pins["B1"] = term


def build(out, liberty, pads=PADS):
    out.mkdir(parents=True, exist_ok=False)
    graph, gates, inputs, outputs = compact.synthesize(out, liberty)
    for carry in (171, 174):
        factor_carry(graph, gates, carry)
    # Swap equivalent inputs on the compound gates along the carry paths.
    for net in (171, 174, 239, 262, 270, 43, 265, 268, 234):
        pins = gates[net][1]
        pins["B1"], pins["B2"] = pins["B2"], pins["B1"]
    design = mapper.assemble(graph, gates, inputs, outputs, 3, None, pulse=True,
                             assignment=cut(graph, outputs))
    mapper.emit(out, design)
    report = dict(base_sha256=retime.digest(out / "mapped.v"), load_ff=1.8, skip_first=False)
    before = retime.timing(design, report, liberty)
    retime.check_sinks(design, pads)
    edits = [dict(sink=pin, count=1, cell=mapper.PREFIX + "clkdlybuf4s25_1") for pin in pads]
    balance.insert(design, edits)
    after = retime.timing(design, report, liberty)
    mapper.emit(out, design)
    mapper.prove(out, design, liberty)
    design["sha256"] = {path.name: retime.digest(path)
                        for path in (mapper.RTL, liberty, out / "mapped.v")}
    report.update(edits=edits, mapped_sha256=design["sha256"]["mapped.v"],
                  stages=[dict(stage=i, before=a, after=b) for i, (a, b) in
                          enumerate(zip(before, after, strict=True))])
    report["delay_area_um2"] = balance.delay_area(report)
    route.write_json(out / "design.json", design)
    route.write_json(out / "balance.json", report)
    return screen.measure(out, liberty, screen.relay_area(screen.LEF))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=route.OPENROAD / "test/sky130hd" / mapper.TT)
    parser.add_argument("--pad", nargs="*", default=PADS, help="override the default delay sinks")
    args = parser.parse_args()
    print(build(args.out, args.liberty, args.pad))


if __name__ == "__main__":
    main()
