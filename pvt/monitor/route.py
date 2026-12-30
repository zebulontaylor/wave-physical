#!/usr/bin/env python3
"""Route the structural four-tap monitor in a fresh, locked physical build."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = HERE / "pvt_sensor_wave.v"
TOP = SOURCE.stem
OUT = ROOT / "build/pvt/monitor"
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
import screen
from pvt.monitor.check import CORE_UM
from equiv.check import check as equivalence


def route(base, source):
    mapped = base / TOP
    routed = base / "route" / TOP
    tt = Path(os.environ["SKY130HD"]).resolve() / f"{screen.PREFIX}{screen.CORNERS[0]}.lib"
    base.mkdir(parents=True)
    mapped.mkdir()
    # Boolean optimization would collapse the delay chain.
    shutil.copyfile(source, mapped / "mapped.v")
    (mapped / "map.ys").write_text(f'''read_liberty -lib -ignore_miss_func "{tt}"
read_verilog -noautowire mapped.v
hierarchy -check -top {TOP}
check -assert
tee -o stats.json stat -json -liberty "{tt}"
write_json mapped.json
''')
    screen.run(["yosys", "map.ys"], mapped, "yosys.log")
    screen.inventory(mapped, TOP, (1, 4, 0))
    subprocess.run([ROOT / "route/run.sh", "--top", TOP], check=True, env={
        **os.environ, "WAVE_BUILD_DIR": str(base), "WAVE_CORE_UM": str(CORE_UM[source.name]),
        "WAVE_CLOCK_PORT": "clk", "WAVE_LAUNCH_STAGES": "0"})
    proof = equivalence(TOP, mapped / "mapped.v", routed / "routed.v", tt, routed=True)
    screen.dump(routed / "equivalence.json", proof)
    print(routed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", help="new directory name under build/pvt/monitor")
    variants = parser.add_mutually_exclusive_group()
    variants.add_argument("--short", action="store_const", dest="source", const=HERE / "short.v",
                          help="shorten the final delay segment")
    variants.add_argument("--mixed", action="store_const", dest="source", const=HERE / "mixed.v",
                          help="mix gate and metal delays in the first segment")
    variants.add_argument("--mixed-r3", action="store_const", dest="source", const=HERE / "mixed_r3.v",
                          help="separate the two SS 1.60 V points at the last tap")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", args.trial):
        parser.error("invalid trial name")
    try:
        route(OUT / args.trial, args.source or SOURCE)
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except (OSError, KeyError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
