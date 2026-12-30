"""Intersect the two pulse schedules with the routed 4x4 register checks."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from ws4_m2.audit import audit
from ws4_m2.sta_array import LIB_DIR, run_array_sta


def check(root, ocv, libs, prefix):
    slots = []
    for slot in (0, 1):
        path = root / f"{prefix}_slot{slot}.json"
        run_array_sta(root, root / "array4", 4, ocv, path, slot=slot, fast=True, libraries=libs)
        slots.append(json.loads(path.read_text()))

    rows = []
    for lib, a, b in zip(libs, *slots, strict=True):
        if not a["corner"] == b["corner"] == lib.stem.removeprefix("sky130_fd_sc_hd__"):
            raise ValueError("Slot reports do not match the requested Liberty corner")
        args = SimpleNamespace(root=root, array=root / "array4", period_ps=1500, ocv=ocv)
        ff = audit(args, lib)
        lo = max(a["t_lo_ps"], b["t_lo_ps"], ff["setup_floor_ps"])
        hi = min(a["t_hi_ps"], b["t_hi_ps"], ff["overwrite_ceiling_ps"])
        hold = ff["groups"]["all_ff"]["hold"]["slack_ps"]
        passed = a["passed"] and b["passed"] and hold >= 0 and hi > 1.15 * lo
        row = dict(corner=a["corner"], passed=passed, ocv=ocv,
                   lo_ps=round(lo, 2), hi_ps=round(hi, 2), ff_hold_ps=round(hold, 2),
                   audit_at_1500_ps=ff)
        rows.append(row)
        print(f"{row['corner']:18} {'PASS' if passed else 'FAIL'} "
              f"{lo:8.1f} .. {hi:8.1f} ps, FF hold {hold:+.1f} ps", flush=True)
    (root / f"{prefix}.json").write_text(json.dumps(rows, indent=2, allow_nan=False) + "\n")
    return all(row["passed"] for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--tt", action="store_true")
    args = parser.parse_args()
    tt = list(LIB_DIR.glob("sky130_fd_sc_hd__tt_025C_1v80.lib"))
    libs = sorted(LIB_DIR.glob("sky130_fd_sc_hd__*.lib"))
    if len(tt) != 1 or len(libs) != 16:
        raise ValueError("Expected 16 libraries including TT 1.8 V, 25 C")
    nominal = check(args.root, 0, tt, "tt")
    varied = check(args.root, .05, tt if args.tt else libs, "tt_ocv" if args.tt else "ocv")
    if not (nominal and varied):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
