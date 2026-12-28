#!/usr/bin/env python3
"""Export propagation delays for the routed parity_wave diagnostic."""

import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from screen import CORNERS, PREFIX, check_annotation, digest, run

ROUTE = ROOT / "build/route/parity_wave"
OUT = ROOT / "build/gate"


def tag_arcs(lib):
    # OpenSTA otherwise writes two indistinguishable IOPATHs per input.
    # With the other input low, XOR is positive unate and XNOR is negative.
    text = lib.read_text()
    for name in ("xor2_1", "xnor2_1"):
        start = text.index(f'cell ("{PREFIX}{name}"')
        end = text.index('cell ("', start + 1)
        seen = set()

        def tag(match):
            pin, sense = match.groups()
            seen.add((pin, sense))
            other = "B" if pin == "A" else "A"
            level = int((name == "xor2_1") != (sense == "positive"))
            return match[0] + f"""\n                sdf_cond : "{other} == 1'b{level}";"""

        cell, count = re.subn(
            r'timing \(\) \{.*?related_pin : "([AB])";.*?timing_sense : "(negative|positive)_unate";',
            tag, text[start:end], flags=re.S)
        if count != 4 or len(seen) != 4:
            raise ValueError(f"{lib}: unexpected timing arcs for {name}")
        text = text[:start] + cell + text[end:]
    return text


def export(corner, lib):
    key = corner[:2]
    work = OUT / key
    work.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=work) as tmp:
        tagged = Path(tmp) / lib.name
        tagged.write_text(tag_arcs(lib))
        run(["sta", "-no_init", "-exit", str(ROOT / "gate/export.tcl")], work, "sta.log",
            TOP="parity_wave", LIB=str(tagged), NETLIST=str(ROUTE / "routed.v"),
            PARASITICS=str(ROUTE / "routed.spef"), INTERNAL="0")
    if "Warning:" in (work / "sta.log").read_text():
        raise ValueError(f"Inspect OpenSTA warnings in {work / 'sta.log'}")
    check_annotation(work / "parasitics.rpt")
    if (work / "paths.tsv").read_bytes() != (ROUTE / corner / "paths.tsv").read_bytes():
        raise ValueError(f"{key}: tagged library changed endpoint timing")
    sdf = (work / "raw.sdf").read_text()

    # The diagnostic models only propagation, including the flops' rising CLK to Q.
    sdf, checks = re.subn(r"  \(TIMINGCHECK\n.*?\n  \)\n", "", sdf, flags=re.S)
    sdf = sdf.replace("(IOPATH CLK Q ", "(IOPATH (posedge CLK) Q ")
    if (checks != 65 or sdf.count("(IOPATH (posedge CLK) Q ") != 65
            or sdf.count("(COND ") != 4 * 63 or "(INTERCONNECT _126_/Q result " not in sdf):
        raise ValueError(f"{key}: unexpected flip-flop or parity arc count")
    # Stop at the capture Q. VCS maps a path up to the output port
    # onto Q itself, which can replace the capture delay.
    sdf = re.sub(r"    \(INTERCONNECT _126_/Q result .*\n", "", sdf)
    path = OUT / f"{key}.sdf"
    path.write_text(sdf)
    print(f"{path}: {sdf.count('(IOPATH ')} cell arcs, {sdf.count('(INTERCONNECT ')} wires")


def main():
    if not os.getenv("SKY130HD"):
        sys.exit("Set SKY130HD to the directory containing SKY130 HD Liberty files.")
    libs = {c: Path(os.environ["SKY130HD"]) / f"{PREFIX}{c}.lib" for c in CORNERS}
    hashes = json.loads((ROUTE / "summary.json").read_text())["sha256"]
    for path in [ROUTE / "routed.v", ROUTE / "routed.spef", *libs.values()]:
        if hashes[path.name] != digest(path):
            sys.exit(f"{path} changed. Repeat the routed timing screen.")
    OUT.mkdir(exist_ok=True, parents=True)
    for corner, lib in libs.items():
        export(corner, lib)


if __name__ == "__main__":
    main()
