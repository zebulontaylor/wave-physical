#!/usr/bin/env python3
"""Route the common five-word FIFO and its reservation control once."""

import argparse
from collections import defaultdict
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
from equiv.check import audit
from screen import CORNERS, PREFIX, digest, dump, run
from trial import balance, fingerprints, read

RTL = ROOT.parent / "wave-array/elastic/wave_boundary.sv"
TOP = "boundary_wave"
CORE = 220


def buffering(modules):
    """Split the five word enables and three read selects into ten-bit banks."""
    loads = defaultdict(list)
    cells = modules[TOP]["cells"]
    for inst, cell in cells.items():
        for pin, (bit,) in cell["connections"].items():
            if cell["port_directions"][pin] == "input":
                loads[bit].append(f"{inst}/{pin}")
    edits = []
    for inst, cell in cells.items():
        bit, = [n for pin, (n,) in cell["connections"].items()
                if cell["port_directions"][pin] == "output"]
        pins = loads[bit]
        if len(pins) == 40:
            for start in range(0, 40, 10):
                edits.append(dict(sink=pins[start], also=pins[start+1:start+10],
                                  count=1, cell=PREFIX + "buf_4"))
        # Give the control gates driving counters and banks a larger output stage.
        family, size = cell["type"].rsplit("_", 1)
        target = 4 if len(pins) >= 8 else 2
        if len(pins) >= 3 and int(size) < target and f"{family}_{target}" in modules:
            edits.append(dict(instance=inst, resize=f"{family}_{target}"))
    if sum("sink" in spec for spec in edits) != 32:
        raise ValueError("expected eight forty-load controls")
    return edits


def make_design(base, tt):
    folder = base / TOP
    folder.mkdir(parents=True)
    (folder / "map.ys").write_text(f"""read_verilog -sv "{RTL}"
synth -top wave_boundary -flatten -noabc
rename wave_boundary {TOP}
dfflibmap -liberty "{tt}"
abc -dont_use {PREFIX}lpflow_* -liberty "{tt}"
clean -purge
rename -enumerate
write_verilog -noattr -noexpr mapped.v
read_liberty -lib -ignore_miss_func "{tt}"
check -assert
write_json mapped.json
""")
    run(["yosys", "map.ys"], folder, "yosys.log")
    before = read(folder / "mapped.json")["modules"]
    edits = buffering(before)
    plan = base / "plan.json"
    dump(plan, dict(top=TOP, mapped_sha256=digest(folder / "mapped.v"), edits=edits))
    balance(folder, TOP, plan, tt)
    audit(edits, before[TOP], read(folder / "mapped.json")["modules"][TOP], False)
    dump(base / "inputs.json", fingerprints([RTL, tt, folder / "mapped.v", folder / "mapped.json",
                                              folder / "base.json", folder / "plan.json",
                                              folder / "stats.json"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", help="fresh directory under build/boundary")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.trial):
        parser.error("invalid trial name")
    base = ROOT / "build/boundary" / args.trial
    tt = Path(os.environ["SKY130HD"]).resolve() / (PREFIX + CORNERS[0] + ".lib")
    make_design(base, tt)
    subprocess.run([str(ROOT / "route/run.sh"), "--top", TOP], cwd=ROOT, check=True,
                   env=dict(os.environ, WAVE_BUILD_DIR=str(base), WAVE_CLOCK_PORT="clk",
                            WAVE_CORE_UM=str(CORE), WAVE_LAUNCH_STAGES="0"))
    subprocess.run([sys.executable, "-B", str(HERE / "report.py"), str(base)], check=True)


if __name__ == "__main__":
    main()
