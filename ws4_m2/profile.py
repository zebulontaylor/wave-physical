"""Measure the data window at every input pin in column zero."""
from pathlib import Path
import sys
import json
import os
import subprocess
from tempfile import TemporaryDirectory

from ws4_m2.audit import STA
from ws4_pvt.sta_pvt import LIB_DIR

PROFILE = STA.split("proc measure")[0] + r"""
set_case_analysis 0 [get_pins {g_0/gen_wtog_s/Q g_0/u_rt/Q}]
report_checks -unconstrained -path_delay min_max > /dev/null
set base [get_property [get_pins m_r0_c0/u_aq_0/CLK] arrival_min_rise]
foreach p [get_pins {m_r0_c0/reg_*/*}] {
    set lo [expr {1000 * (min([get_property $p arrival_min_rise],[get_property $p arrival_min_fall]) - $base)}]
    set hi [expr {1000 * (max([get_property $p arrival_max_rise],[get_property $p arrival_max_fall]) - $base)}]
    if {$lo > -1000 && $hi < 15000} {
        puts [format "DATA %s %.1f %.1f" [get_full_name $p] $lo $hi]
    }
}
"""


def measure(root):
    root = root.resolve()
    with TemporaryDirectory() as tmp:
        Path(tmp, "pins.tcl").write_text(PROFILE)
        lib = next(LIB_DIR.glob("*tt_025C_1v80.lib"))
        p = subprocess.run(["sta", "-no_init", "-exit", "pins.tcl"], cwd=tmp, text=True,
                           env=dict(os.environ, ROOT=str(root), ARRAY=str(root/"array4"), LIB=str(lib), OCV="0"),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if p.returncode or "Error:" in p.stdout:
            raise ValueError(p.stdout[-1200:])
    pins = {}
    for line in p.stdout.splitlines():
        if line.startswith("DATA "):
            _, pin, lo, hi = line.split()
            pins[pin.removeprefix("m_r0_c0/reg_")] = [float(lo), float(hi)]
    return pins


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    data = measure(folder)
    (folder/"pins.json").write_text(json.dumps(data, indent=2) + "\n")
    for k, v in data.items():
        if k.endswith("/D") and not k.startswith("slot1"):
            print(k, *v)
