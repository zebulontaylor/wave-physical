#!/usr/bin/env python3
"""Route one proved deep pipeline with the physical trial's standard constraints."""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from screen import CORNERS, PREFIX, digest, screen
from trial import finalize, fingerprints, read, verify_hashes

TOP = "tiledcompact_pipe"
CORE = 260
RTL = ROOT.parent / "wave-array/rtl"
SOURCES = [RTL / "tiledcompact.sv", RTL / "dot4compact.sv"]


def validate(spec, hashes, sources, library):
    depth, middle = spec["pipeline_cycles"], spec["midpoint_bits"]
    if (spec["top"] != TOP or type(depth) is not int or depth < 2 or type(middle) is not int
            or middle <= 0):
        raise ValueError("invalid compact tile dimensions")
    proof = spec["rtl_equivalence"]
    expected = dict(top=TOP, equivalent=True, capture_edge=depth + 1,
                    registers=104 + middle, output_bits=40, rtl_sha256=sources,
                    mapped_sha256=hashes["mapped.v"], cells_sha256=library)
    if any(proof.get(k) != v for k, v in expected.items()):
        raise ValueError("depth, source, library, or mapped design differs from the tile proof")
    if proof["proof_sha256"] != hashes["proof.ys"]:
        raise ValueError("changed SAT script")
    widths = spec["stage_widths"]
    if (len(widths) != depth + 1 or widths[0] != 64 or widths[-1] != 40
            or any(type(w) is not int or w < 1 for w in widths)
            or sum(widths[1:-1]) != middle):
        raise ValueError("wrong bank widths for pipeline depth")
    return depth, (64, 40, middle)


def run(build, verify_only=False):
    folder = build / TOP
    route = build / "route" / TOP
    pdk = Path(os.environ["SKY130HD"]).resolve()
    libs = {c: pdk / (PREFIX + c + ".lib") for c in CORNERS}
    artifacts = [folder / f for f in
                 ("mapped.v", "mapped.json", "tile_map.json", "stats.json", "proof.ys", "proof.log")]
    files = [*artifacts, *SOURCES, *libs.values()]
    hashes = fingerprints(files)
    depth, counts = validate(read(folder / "tile_map.json"), hashes, fingerprints(SOURCES),
                             hashes[libs[CORNERS[0]].name])
    if "SAT proof finished - no model found: SUCCESS!" not in (folder / "proof.log").read_text():
        raise ValueError("missing completed SAT proof")
    if (folder / "plan.json").exists():
        raise ValueError("a pipeline map must already contain the complete implementation")
    if verify_only:
        print(f"{TOP} K={depth}, {sum(counts)} registers")
        return
    if route.exists():
        raise ValueError(f"existing layout at {route}")
    args = SimpleNamespace(guard_ps=20, uncertainty_ps=20, launch_clock_stages=0, routed=False)
    options = dict(build=build, source=SOURCES[0], expected_counts=counts,
                   remap=False, extra_rtl=SOURCES[1:])
    screen(args, "tiledcompact", "pipe", libs, **options)
    subprocess.run([ROOT / "route/run.sh", "--top", TOP], check=True,
                   env=dict(os.environ, WAVE_BUILD_DIR=str(build), WAVE_CLOCK_PORT="clk",
                            WAVE_LAUNCH_STAGES="0", WAVE_CORE_UM=str(CORE)))
    args.routed = True
    screen(args, "tiledcompact", "pipe", libs, **options)
    verify_hashes(files, hashes)
    finalize(build, TOP, SOURCES, libs, CORE, counts, pipeline_cycles=depth)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", help="prepared layout name under build/trials")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.trial):
        parser.error("invalid trial name")
    run(ROOT / "build/trials" / args.trial, args.verify_only)
