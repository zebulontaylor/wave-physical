"""Combine a compact dot cut, compressor regrouping and staggered E leaves.

From wave-physical, extract surfing/single_rail/evidence/lean2.tar.xz into lean.
Run python3 -B -m surfing.single_rail.lean_combo lean combined, then route
the new mapping and fit a pulse schedule on its extracted wiring.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import balance, lean_cut, lean_leaf, lean_logic, lean_pad, map as mapper, retime, route


EARLY_E = (34, 35, 36, 173, 125, 237, 268, 265)
FAST_A = (34, 35, 36, 37, 125, 169, 173, 233)
LATE1 = (41, 42, 43)


def rewrite(graph, gates, _inputs):
    # Pair carries 199 and 193 and feed 196 directly. The cut exchanges
    # 171 and 233 so the sum at g236 no longer waits for g233.
    triples = [(230, 231, 199, 193, 196)]
    lean_logic.regroup(gates, triples)
    swaps = [
        "g236/A/B", "g230/A/B", "g196/B1/B2", "g229/A/B", "g237/A1/A2",
        "g237/B1/B2", "g239/B1/B2", "g270/B1/B2", "g127/A/B", "g176/A/B",
        "g262/B1/B2", "g43/B1/B2",
    ]
    lean_cut.swap_inputs(gates, swaps)
    graph.clear()
    graph.add_edges_from((src, net) for net, (_, pins) in gates.items() for src in pins.values())
    return dict(triples=triples, swaps=swaps)


def build(source, out, liberty, *, early_e=EARLY_E, fast_a=FAST_A, late1=LATE1):
    """Prove the modified cut and the final netlist after the clock and delay edits."""
    if out.exists():
        raise FileExistsError(out)
    with TemporaryDirectory() as tmp:
        work = Path(tmp) / "cut"
        report = lean_cut.build(
            source, work, liberty, advance=[258, 259, 260], exchange=[171, 233],
            remove=["l0_231/D", "l0_234/D", "l0_256/D", "l0_36/D"],
            add=["l0_173/D", "l0_268/D", "l1_39/D"], rewrite=rewrite,
        )
        design = json.loads((work / "design.json").read_text())
        compress = ["l0_34/D", "l0_265/D"]
        edits = lean_pad.revise(design, report, remove=[], add=[], compress=compress, swaps=[])
        lean_leaf.regroup(design, early_e=early_e, fast_a=fast_a, late1=late1)
        mapper.emit(work, design)
        report["base_sha256"] = retime.digest(work / "mapped.v")
        balance.insert(design, edits)
        for stage, after in zip(report["stages"], retime.timing(design, report, liberty), strict=True):
            stage.update(after=after, target_ps=after["spread_ps"])
        mapper.emit(work, design)
        mapper.prove(work, design, liberty)
        design["sha256"]["mapped.v"] = retime.digest(work / "mapped.v")
        report.pop("cell")
        report.update(
            mapped_sha256=design["sha256"]["mapped.v"], edits=edits, compress=compress,
            clock_rewire=dict(early_e=early_e, fast_a=fast_a, late1=late1, fast_topology="split"),
        )
        report["delay_area_um2"] = balance.delay_area(report)
        route.write_json(work / "design.json", design)
        route.write_json(work / "balance.json", report)
        shutil.copytree(work, out)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=Path(
        os.environ.get("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    parser.add_argument("--early-e", type=int, nargs="+", default=EARLY_E,
                        help="bank 0 relays on the first E buffer")
    parser.add_argument("--fast-a", type=int, nargs="+", default=FAST_A,
                        help="bank 0 relays on the first FAST branch")
    parser.add_argument("--late1", type=int, nargs="*", default=LATE1,
                        help="bank 1 relays on the second E buffer")
    print(json.dumps(build(**vars(parser.parse_args())), indent=2))


if __name__ == "__main__":
    main()
