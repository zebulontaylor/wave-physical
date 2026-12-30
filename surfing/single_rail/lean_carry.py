"""Move the propagate and generate terms for sum bit 4 before the FAST cut.

From wave-physical, pass a compact two-bank cut with g172 in bank 1.
The new mapping needs its own route and pulse schedule.

python3 -B -m surfing.single_rail.lean_carry cut2 carry4 --generate --carry-or
"""

import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import balance, compact, lean_cut, map as mapper, retime, route


def split_carry(graph, gates, assignment):
    """Replace the two raw inputs crossing the cut with their XOR and AND."""
    if (gates[172] != ("xnor2_1", dict(A=173, B=125))
            or gates[174] != ("o22ai_1", dict(A1=173, A2=125, B1=172, B2=169))
            or gates[38] != ("xor2_1", dict(A=172, B=169))
            or 272 in graph or any(assignment[n] for n in (173, 125, 169))
            or any(assignment[n] != 1 for n in (172, 174, 38))
            or any(set(graph.successors(n)) != {172, 174} for n in (173, 125))
            or set(graph.successors(172)) != {38, 174}):
        raise ValueError("expected the compact bit-4 compressor across the cut")

    # The original pair XOR is inverted. With positive propagate p and
    # generate g, the sum is !(p ^ c) and the carry is !(g | (p & c)).
    gates[172] = ("xor2_1", dict(A=173, B=125))
    gates[272] = ("and2_1", dict(A=125, B=173))
    gates[174] = ("a22oi_1", dict(A1=272, A2=272, B1=172, B2=169))
    gates[38] = ("xnor2_1", dict(A=172, B=169))
    assignment[172] = assignment[272] = 0
    graph.remove_edges_from([(173, 174), (125, 174)])
    graph.add_edges_from([(125, 272), (173, 272), (272, 174)])


def generate_term(graph, gates, assignment):
    """Delay the direct generate branch into g237 without loading its XOR output."""
    if (gates[237] != ("a22oi_1", dict(A1=230, A2=203, B1=235, B2=233))
            or 275 in graph or any(assignment[n] != 0 for n in (230, 203, 237))):
        raise ValueError("expected the first-bank g237 carry")
    gates[275] = ("and2_1", dict(A=230, B=203))
    gates[237][1].update(A1=275, A2=275)
    assignment[275] = 0
    graph.remove_edges_from([(230, 237), (203, 237)])
    graph.add_edges_from([(230, 275), (203, 275), (275, 237)])


def carry_or_path(graph, gates, assignment):
    """Give g239 a separate propagate path through NOR and INV.

    The carry already includes the AND term, so replacing a XOR b by
    a OR b only changes the case where both inputs generate a carry.
    """
    if (gates[238] != ("xor2_1", dict(A=171, B=236))
            or gates[239] != ("a22oi_1", dict(A1=171, A2=236, B1=174, B2=238))
            or 273 in graph or 274 in graph or any(assignment[n] != 1 for n in (238, 239))):
        raise ValueError("expected the second-bank g239 carry with its XOR on B2")
    gates[273] = ("nor2_1", dict(A=171, B=236))
    gates[274] = ("inv_1", dict(A=273))
    gates[239][1]["B2"] = 274
    assignment[273] = assignment[274] = 1
    graph.remove_edge(238, 239)
    graph.add_edges_from([(171, 273), (236, 273), (273, 274), (274, 239)])


def build(source, out, liberty, *, generate=False, carry_or=False):
    """Replay the compact cut, recode the carry, and prove the new mapping."""
    if out.exists():
        raise FileExistsError(out)
    original = json.loads((source / "design.json").read_text())
    report = json.loads((source / "balance.json").read_text())
    hashes = {path.name: retime.digest(path) for path in (mapper.RTL, liberty, source / "mapped.v")}
    if (liberty.name != mapper.TT or original["sha256"] != hashes
            or report["mapped_sha256"] != hashes["mapped.v"] or len(original["banks"]) != 2):
        raise ValueError("expected a two-bank cut with its original library and RTL")

    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        mapping = compact.synthesize(work, liberty)
        graph, gates, inputs, _ = mapping
        assignment = dict.fromkeys(inputs, 0)
        assignment.update({int(c["name"][1:]): c["stage"] for c in original["cells"]
                           if c["name"].startswith("g") and c["type"] not in mapper.DELAYS})
        lean_cut.swap_inputs(gates, report.get("swap", ()))
        base = mapper.assemble(*mapping, 2, None, pulse=True, assignment=assignment)
        balance.insert(base, report["edits"])
        base["sha256"] = hashes
        mapper.emit(work, base)
        if base != original or retime.digest(work / "mapped.v") != hashes["mapped.v"]:
            raise ValueError("source differs from compact logic and delay edits")

        split_carry(graph, gates, assignment)
        if carry_or:
            carry_or_path(graph, gates, assignment)
        if generate:
            generate_term(graph, gates, assignment)
        design = mapper.assemble(*mapping, 2, None, pulse=True, assignment=assignment)
        mapper.emit(work, design)
        base_hash = retime.digest(work / "mapped.v")
        edits = [edit for edit in report["edits"] if edit["sink"] != "l0_173/D"]
        retime.check_sinks(design, (edit["sink"] for edit in edits))
        before = retime.timing(design, report, liberty)
        balance.insert(design, edits)
        after = retime.timing(design, report, liberty)
        mapper.emit(work, design)
        mapper.prove(work, design, liberty)
        source_hash = hashes["mapped.v"]
        hashes["mapped.v"] = retime.digest(work / "mapped.v")
        design["sha256"] = hashes
        stages = [dict(stage=i, before=a, after=b, target_ps=b["spread_ps"])
                  for i, (a, b) in enumerate(zip(before, after, strict=True))]
        updated = dict(base_sha256=base_hash, mapped_sha256=hashes["mapped.v"], edits=edits,
                       stages=stages, load_ff=report["load_ff"], cell=report["cell"],
                       allowance_ps=report["allowance_ps"], skip_first=False,
                       source_sha256=source_hash, split_carry=174)
        if generate:
            updated["generate"] = 237
        if carry_or:
            updated["carry_or"] = 239
        updated["delay_area_um2"] = balance.delay_area(updated)
        route.write_json(work / "design.json", design)
        route.write_json(work / "balance.json", updated)
        shutil.copytree(work, out, ignore=shutil.ignore_patterns("logic.json", "synth.*"))
        return updated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--generate", action="store_true", help="compute the g237 generate term separately")
    parser.add_argument("--carry-or", action="store_true", help="use a separate OR for g239 with g238 on B2")
    parser.add_argument("--liberty", type=Path, default=route.OPENROAD / "test/sky130hd" / mapper.TT)
    args = parser.parse_args()
    print(json.dumps(build(**vars(args)), indent=2))


if __name__ == "__main__":
    main()
