#!/usr/bin/env python3
"""Refit a single capture clock buffer to an existing tile placement."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from screen import CORNERS, PREFIX, digest, dump, screen
from trial import finalize, fingerprints, read, verify_hashes

TOP = "tiledcompact_wave"
RTL = ROOT.parent / "wave-array/rtl"
SOURCES = [RTL / "tiledcompact.sv", RTL / "dot4compact.sv"]
ORIENT = {"N": "R0", "FS": "MX", "FN": "MY", "S": "R180"}


def placement(text, cells):
    placed = {}
    for name, kind, x, y, orient in re.findall(
            r"^ +- (\w+) (\w+) \+ PLACED \( (\d+) (\d+) \) (\w+) ;$", text, re.M):
        if name in cells:
            if cells[name]["type"] != kind or name in placed:
                raise ValueError(f"wrong or duplicate cell {name}")
            placed[name] = (int(x), int(y), ORIENT[orient])
    if placed.keys() != cells.keys() or "UNITS DISTANCE MICRONS 1000 ;" not in text:
        raise ValueError("incomplete seed placement or incorrect DEF units")
    return placed


def nets(text):
    rows = re.search(r"^NETS \d+ ;\n(.*?)^END NETS", text, re.M | re.S)[1]
    return dict(re.findall(r"^    - (\S+) (.*?);\n", rows, re.M | re.S))


def refit(source, build):
    base = source / TOP
    old = source / "route" / TOP
    folder = build / TOP
    route = build / "route" / TOP
    libs = {c: Path(os.environ["SKY130HD"]).resolve() / (PREFIX + c + ".lib") for c in CORNERS}
    spec = read(old / "trial.json")
    if (spec["wave_cycles"] != 3 or spec["core_um"] != 260 or spec["bits"] != [64, 40, 0]
            or spec["launch_clock_stages"] or spec.get("capture_clock_stages", 0)):
        raise ValueError("expected an unshifted, three-wave tile")
    names = ("mapped.json", "mapped.v", "stats.json", "tile_map.json", "base.v", "base.json", "plan.json")
    verify_hashes([base / n for n in names], spec["sha256"])
    verify_hashes([*SOURCES, *libs.values()], read(base / "summary.json")["sha256"])
    cells = read(base / "mapped.json")["modules"][TOP]["cells"]
    original = (old / "routed.def").read_text()
    locations = placement(original, cells)
    folder.mkdir(parents=True)
    for name in names:
        shutil.copyfile(base / name, folder / name)
    (folder / "seed.tsv").write_text("".join(f"{n}\t{x}\t{y}\t{o}\n"
                                            for n, (x, y, o) in locations.items()))
    inputs = [folder / name for name in (*names, "seed.tsv")]
    inputs += [*SOURCES, *libs.values(), old / "routed.def", old / "trial.json"]
    hashes = fingerprints(inputs)
    opts = dict(build=build, source=SOURCES[0], extra_rtl=SOURCES[1:],
                expected_counts=tuple(spec["bits"]), remap=False)
    args = SimpleNamespace(guard_ps=20, uncertainty_ps=20, capture_clock_stages=1, routed=False)
    screen(args, "tiledcompact", "wave", libs, **opts)
    subprocess.run([ROOT / "route/run.sh", "--top", TOP], check=True,
                   env=dict(os.environ, WAVE_BUILD_DIR=str(build), WAVE_CLOCK_PORT="clk",
                            WAVE_LAUNCH_STAGES="0", WAVE_CAPTURE_STAGES="0",
                            WAVE_CORE_UM="260", WAVE_REFIT_CAPTURE="1"))
    args.routed = True
    screen(args, "tiledcompact", "wave", libs, **opts)
    verify_hashes(inputs, hashes)
    changed = (route / "routed.def").read_text()
    final = placement(changed, cells)
    pins = lambda text: re.search(r"^PINS \d+ ;\n(.*?)^END PINS", text, re.M | re.S)[1]
    old_nets, new_nets = nets(original), nets(changed)
    data = {n for n in old_nets if n != "clk" and not n.startswith("clknet_")}
    if len(data) < len(cells) or pins(original) != pins(changed):
        raise ValueError("external pins moved or incomplete signal net inventory")
    moved = [name for name in cells if locations[name] != final[name]]
    delta = [abs(locations[n][0]-final[n][0]) + abs(locations[n][1]-final[n][1]) for n in moved]
    dump(route / "refit.json", dict(seed=source.name, seed_sha256=hashes, cells=len(cells),
                                   moved_cells=len(moved), max_move_nm=max(delta, default=0),
                                   unchanged_ports=True, nonclock_nets=len(data),
                                   identical_net_records=sum(old_nets[n] == new_nets.get(n) for n in data)))
    finalize(build, TOP, SOURCES, libs, 260, spec["bits"], wave_cycles=3,
             capture_stages=1, refit_capture=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seed")
    parser.add_argument("trial")
    args = parser.parse_args()
    if not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", key) for key in vars(args).values()):
        parser.error("invalid build name")
    refit(ROOT / "build/trials" / args.seed, ROOT / "build/trials" / args.trial)
