#!/usr/bin/env python3
"""Map and route the four-tap controller independently of the sensor."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
from screen import CORNERS, PREFIX, digest, dump, run
from trial import balance
from equiv.check import check

OUT = ROOT / "build/pvt/control"
TOP = "pvt_control_wave"
RTL = ROOT.parent / "wave-array/calibration/pvt"
SOURCES = (RTL / "pvt_decode.sv", RTL / "wave_clock_pvt.sv")
CORE = 100


def sources(base):
    """Use the default RTL or the archived variant inside its own build."""
    if (base / "rtl").is_dir():
        return tuple(base / "rtl" / p.name for p in SOURCES)
    return SOURCES


def sizing(modules):
    """Size the shared counter, status and decoder drivers before routing."""
    cells = modules[TOP]["cells"]
    loads = Counter(bit for cell in cells.values() for pin, (bit,) in cell["connections"].items()
                    if cell["port_directions"][pin] == "input")
    edits = []
    for name, cell in cells.items():
        out, = [bit for pin, (bit,) in cell["connections"].items()
                if cell["port_directions"][pin] == "output"]
        count = loads[out]
        family, strength = cell["type"].rsplit("_", 1)
        # The wider gates in the one-hot decoder drive long routes even
        # with one load. Weak A2111OI drivers exceed the cold SS slew limit.
        wide = family.startswith((PREFIX + "nor4", PREFIX + "or4", PREFIX + "a2111oi"))
        if not wide and count < 3:
            continue
        target = 4 if count >= (3 if wide else 9) else 2
        kind = f"{family}_{target}"
        if kind in modules and target > int(strength):
            edits.append(dict(instance=name, resize=kind))
    return edits


def map_design(base, tt):
    mapped = base / TOP
    mapped.mkdir(parents=True)
    decode, control = sources(base)
    (mapped / "map.ys").write_text(f"""read_verilog -sv "{decode}" "{control}"
synth -top wave_clock_pvt -flatten -noabc
rename wave_clock_pvt {TOP}
delete t:$scopeinfo
dfflibmap -liberty "{tt}"
abc -dont_use {PREFIX}lpflow_* -liberty "{tt}"
clean -purge
rename -hide w:decoder.*
rename -enumerate
write_verilog -noattr -noexpr mapped.v
read_liberty -lib -ignore_miss_func "{tt}"
check -assert
tee -o stats.json stat -json -liberty "{tt}"
write_json mapped.json
""")
    run(["yosys", "map.ys"], mapped, "yosys.log")
    edits = sizing(json.loads((mapped / "mapped.json").read_bytes())["modules"])
    plan = base / "plan.json"
    dump(plan, dict(top=TOP, mapped_sha256=digest(mapped / "mapped.v"), edits=edits))
    balance(mapped, TOP, plan, tt)
    proof = check(TOP, mapped / "base.v", mapped / "mapped.v", tt, plan)
    dump(base / "sizing.json", proof)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", help="new directory under build/pvt/control")
    parser.add_argument("--map-only", action="store_true")
    parser.add_argument("--rtl", type=Path, help="directory with a generated decoder and its controller")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.trial):
        parser.error("invalid trial name")
    base = OUT / args.trial
    tt = Path(os.environ["SKY130HD"]).resolve() / (PREFIX + CORNERS[0] + ".lib")
    base.mkdir(parents=True)
    if args.rtl:
        (base / "rtl").mkdir()
        for path in SOURCES:
            shutil.copyfile(args.rtl / path.name, base / "rtl" / path.name)
    inputs = (*sources(base), tt)
    hashes = {p.name: digest(p) for p in inputs}
    map_design(base, tt)
    dump(base / "inputs.json", hashes)
    if args.map_only:
        return
    subprocess.run([ROOT / "route/run.sh", "--top", TOP], check=True, env={
        **os.environ, "WAVE_BUILD_DIR": str(base), "WAVE_CORE_UM": str(CORE),
        "WAVE_CLOCK_PORT": "ref_clk", "WAVE_LAUNCH_STAGES": "0"})
    route = base / "route" / TOP
    proof = check(TOP, base / TOP / "mapped.v", route / "routed.v", tt, routed=True)
    dump(route / "equivalence.json", proof)
    if hashes != {p.name: digest(p) for p in inputs}:
        raise ValueError("mapping inputs changed during route")
    print(route)


if __name__ == "__main__":
    main()
