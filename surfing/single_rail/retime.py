"""Move a gate one bank earlier in a balanced compact pulse mapping.

From wave-physical, set SKY130HD to the TT library directory and run

python3 -B -m surfing.single_rail.retime balanced retimed --advance g269 --pad g269/A

Each --pad adds one delay cell to the named input. The output contains a
new mapping, proof and estimated schedule. Route it before fitting pulses.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from . import balance, compact, map as mapper, screen


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def check_sinks(design, sinks):
    """Only data inputs can take a branch delay, including relay D pins."""
    valid = set()
    for cell in design["cells"]:
        if cell["type"] == mapper.RELAY:
            valid.add(cell["name"] + "/D")
        elif cell["name"].startswith("g"):
            output = mapper.output_pin(cell["type"])
            valid.update(cell["name"] + "/" + pin for pin in cell["pins"] if pin != output)
    seen = set()
    for sink in sinks:
        if sink not in valid or sink in seen:
            raise ValueError(f"invalid or repeated delay sink {sink}")
        seen.add(sink)


def timing(design, report, liberty):
    return [balance.bounds(balance.graph(design, i, liberty, report["load_ff"]))
            for i in range(len(design["banks"]))]


def rebuild(variant, work, liberty):
    """Recreate the original cut and replay its delays before changing any banks."""
    design = json.loads((variant / "design.json").read_text())
    report = json.loads((variant / "balance.json").read_text())
    hashes = {path.name: digest(path) for path in (mapper.RTL, liberty, variant / "mapped.v")}
    if (liberty.name != mapper.TT or design["sha256"] != hashes
            or report["mapped_sha256"] != hashes["mapped.v"]):
        raise ValueError("mapping or library hash mismatch")
    if (report["cell"] not in balance.FRACTIONS or report["allowance_ps"] < 0
            or report["load_ff"] <= 0 or len(report["stages"]) != len(design["banks"])):
        raise ValueError("invalid balance settings")
    for edit in report["edits"]:
        if (edit["cell"] != mapper.PREFIX + report["cell"]
                or type(edit["count"]) is not int or edit["count"] <= 0):
            raise ValueError("invalid branch delay")
    if report["delay_area_um2"] != balance.delay_area(report):
        raise ValueError("delay area mismatch")

    graph, gates, inputs, outputs = compact.synthesize(work, liberty)
    for name in ("source.v", "small.lib"):
        if (work / name).read_bytes() != (variant / name).read_bytes():
            raise ValueError(f"compact synthesis mismatch for {name}")
    assignment = dict.fromkeys(inputs, 0)
    for cell in design["cells"]:
        if re.fullmatch(r"g[0-9]+", cell["name"]):
            assignment[int(cell["name"][1:])] = cell["stage"]
    mapping = (graph, gates, inputs, outputs, len(design["banks"]), design["depth_limit"])
    original = mapper.assemble(*mapping, pulse=True, assignment=assignment)
    mapper.emit(work, original)
    if digest(work / "mapped.v") != report["base_sha256"]:
        raise ValueError("base netlist hash mismatch")
    check_sinks(original, (edit["sink"] for edit in report["edits"]))
    before = timing(original, report, liberty)
    balance.insert(original, report["edits"])
    original["sha256"] = hashes
    mapper.emit(work, original)
    if original != design or digest(work / "mapped.v") != hashes["mapped.v"]:
        raise ValueError("mapping differs from the compact graph and delay edits")
    after = timing(original, report, liberty)
    for i, stage in enumerate(report["stages"]):
        if (stage["stage"] != i or stage["target_ps"] <= 0 or stage["before"] != before[i]
                or stage["after"] != after[i]):
            raise ValueError(f"stale timing for bank {i}")
    return mapping, assignment, report


def retime(variant, out, liberty, advance, pads=()):
    """Check the new cut and its delays, then publish the proven mapping."""
    if out.exists():
        raise FileExistsError(out)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        mapping, assignment, report = rebuild(variant, work, liberty)
        if not re.fullmatch(r"g[0-9]+", advance):
            raise ValueError(f"unknown gate {advance}")
        net = int(advance[1:])
        if net not in mapping[1]:
            raise ValueError(f"unknown gate {advance}")
        if not assignment[net]:
            raise ValueError(f"{advance} is already in bank 0")
        assignment[net] -= 1
        design = mapper.assemble(*mapping, pulse=True, assignment=assignment)
        mapper.emit(work, design)
        report["base_sha256"] = digest(work / "mapped.v")
        edits = report["edits"]
        edits.extend(dict(sink=pin, count=1, cell=mapper.PREFIX + report["cell"]) for pin in pads)
        check_sinks(design, (edit["sink"] for edit in edits))
        before = timing(design, report, liberty)
        balance.insert(design, edits)
        after = timing(design, report, liberty)
        for i, stage in enumerate(report["stages"]):
            if after[i]["spread_ps"] > stage["target_ps"]:
                raise ValueError(f"bank {i} exceeds its spread target")
            if after[i]["late_ps"] > before[i]["late_ps"] + report["allowance_ps"]:
                raise ValueError(f"bank {i} exceeds its late allowance")
            stage.update(before=before[i], after=after[i])
        report["delay_area_um2"] = balance.delay_area(report)
        mapper.emit(work, design)
        mapper.prove(work, design, liberty)
        design["sha256"] = {path.name: digest(path) for path in (mapper.RTL, liberty, work / "mapped.v")}
        report["mapped_sha256"] = design["sha256"]["mapped.v"]
        for name, data in (("design", design), ("balance", report)):
            (work / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n")
        summary = screen.measure(work, liberty, screen.relay_area(screen.LEF))
        shutil.copytree(work, out, ignore=shutil.ignore_patterns("logic.json", "synth.*"))
        return dict(summary, variant=out.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path, help="balanced compact mapping")
    parser.add_argument("out", type=Path, help="fresh output directory")
    parser.add_argument("--advance", required=True, help="gate to move one bank earlier")
    parser.add_argument("--pad", action="append", default=[], help="add one delay at a gate or relay input")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    args = parser.parse_args()
    print(json.dumps(retime(args.variant, args.out, args.liberty, args.advance, args.pad), indent=2))


if __name__ == "__main__":
    main()

