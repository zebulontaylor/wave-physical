"""Export a routed compact tile and retain all three unedited SDFs for timing checks."""

import argparse
import os
from pathlib import Path
import re
from shutil import copyfile
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build"
sys.path[:0] = [str(ROOT), str(ROOT / "gate")]
from gate import trial
from gate.check import read
from screen import CORNERS, PREFIX, digest, dump


def require(condition, message):
    if not condition:
        raise ValueError(message)


def directory(name):
    require(re.fullmatch(r"[A-Za-z0-9_]+", name), "invalid trial name")
    return BUILD / "gate" / name


def preflight(name):
    gate = directory(name)
    require(not gate.exists(), f"choose a fresh export, {gate} already exists")
    paths = list((BUILD / "trials" / name / "route").glob("tiledcompact_*/trial.json"))
    require(len(paths) == 1, f"no unique compact tile in {name}")
    route = paths[0].parent
    info = read(paths[0])
    require(info["top"] == route.name and info["bits"][:2] == [64, 40], "unexpected interface")
    libraries = Path(os.environ["SKY130HD"]).resolve()
    summary = read(route / "summary.json")
    hashes = summary["sha256"]
    libs = {corner: libraries / f"{PREFIX}{corner}.lib" for corner in CORNERS}
    for file in (route / "routed.v", route / "routed.spef", route / "timing.json", *libs.values()):
        require(digest(file) == hashes[file.name] == info["sha256"][file.name], f"stale {file}")
    gate.mkdir()
    cells = trial.inventory((route / "routed.v").read_text())
    manifest = trial.interface(route.name, cells)
    manifest.update(route=os.path.relpath(route, ROOT), source_sha256=hashes, annotation={})
    model = None
    for corner, lib in libs.items():
        try:
            generated = trial.export(route, gate, corner, lib, cells, manifest)
        except ValueError as error:
            # Some low-capacitance FF arcs extrapolate below zero. Keep their raw
            # evidence, omit the entire affected corner and never clamp a delay.
            if not str(error).startswith("negative delay at connected or unsupported cell "):
                raise
            tag = corner[:2]
            manifest.setdefault("unavailable", {})[tag] = dict(
                reason=str(error), raw_sdf_sha256=digest(gate / tag / "raw.sdf"))
            print(f"{name} {tag} unavailable: {error}")
            continue
        require(model is None or model == generated, f"models differ at {corner}")
        model = generated
    require(model is not None, "no supported propagation corner")
    for file in ("routed.v", "timing.json"):
        copyfile(route / file, gate / file)
    (gate / "cells.v").write_text(model)
    (gate / "gate_tb.sv").write_text(trial.bench(name, manifest))
    manifest["sha256"] = {f: digest(gate / f) for f in ("routed.v", "timing.json", "cells.v", "gate_tb.sv")}
    dump(gate / "manifest.json", manifest)
    if route.name == "tiledcompact_wave":
        dump(gate / "directional.json", trial.directional_limits(gate, manifest))
        manifest["sha256"]["directional.json"] = digest(gate / "directional.json")
        dump(gate / "manifest.json", manifest)
    print(f"{gate}: use prepare_depth.py to generate a separate gate regression")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="completed trial under build/trials")
    args = parser.parse_args()
    try:
        preflight(args.name)
    except (OSError, KeyError, ValueError) as ex:
        parser.error(str(ex))
