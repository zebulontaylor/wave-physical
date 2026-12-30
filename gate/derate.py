#!/usr/bin/env python3
"""Make separate single-period gate trials for a synthetic spatial delay field."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "wave-eda"))
from replay.variation import derate


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def prepare(source, tag, mode, percent, periods):
    info = json.loads((source / "manifest.json").read_text())
    if "synthetic" in info or not percent or min(periods) < 1 or len(set(periods)) != len(periods):
        raise ValueError("use a nominal trial, a nonzero perturbation and unique positive periods")
    route = ROOT / info["route"]
    layout = route / "routed.def"
    sdf = source / f"{tag}.sdf"
    annotation = info["annotation"][tag]
    hashes = info["sha256"]
    files = ("routed.v", "cells.v", "gate_tb.sv", "timing.json")
    for path in [*(source / file for file in files), route / "routed.v"]:
        if digest(path) != hashes[path.name]:
            raise ValueError(f"{path} differs from the nominal manifest")
    if digest(sdf) != annotation["sdf_sha256"]:
        raise ValueError(f"{sdf} differs from the nominal manifest")
    text, count = derate(sdf.read_text(), layout.read_text(), mode, percent)
    changed_hash = sha256(text.encode()).hexdigest()
    if changed_hash == annotation["sdf_sha256"]:
        raise ValueError("no SDF change")
    prefix = f"../gate/{source.name}/"
    tb = (source / "gate_tb.sv").read_text()
    if tb.count(prefix + sdf.name) != 1:
        raise ValueError(f"expected one annotation of {sdf.name} in the nominal bench")
    info["synthetic"] = dict(source=source.name, source_manifest_sha256=digest(source / "manifest.json"),
                             tag=tag, mode=mode, percent=percent, changed_cells=count,
                             sdf_sha256=changed_hash, source_sdf_sha256=annotation["sdf_sha256"],
                             routed_def_sha256=digest(layout))
    # Original setup/hold budgets stay fixed. Only the propagation SDF changes.
    info["annotation"] = {tag: {**annotation, "sdf_sha256": changed_hash}}
    for period in periods:
        name = f"synthetic_{source.name}_{tag}_{changed_hash[:12]}_{period}"
        out = source.parent / name
        out.mkdir()
        for file in ("routed.v", "cells.v", "timing.json"):
            shutil.copyfile(source / file, out / file)
        (out / "gate_tb.sv").write_text(tb.replace(prefix, f"../gate/{name}/"))
        (out / sdf.name).write_text(text)
        info["sha256"] = {file: digest(out / file) for file in files}
        (out / "manifest.json").write_text(json.dumps(info, indent=2) + "\n")
        (out / "cases.json").write_text(json.dumps([[tag, period, 2]]) + "\n")
        print(name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="nominal trial name under build/gate")
    parser.add_argument("tag", choices=("tt", "ff", "ss"))
    parser.add_argument("mode", choices=("upper", "split", "x", "y"))
    parser.add_argument("percent", type=int)
    parser.add_argument("periods", nargs="+", type=int, metavar="PERIOD_PS")
    args = parser.parse_args()
    if not re.fullmatch(r"[\w][\w.-]*", args.source):
        parser.error("invalid trial name")
    try:
        prepare(ROOT / "build/gate" / args.source, args.tag, args.mode, args.percent, args.periods)
    except (ValueError, KeyError, OSError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
