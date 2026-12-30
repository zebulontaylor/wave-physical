"""Run the complete across-corner and between-corner ngspice PVT verification suite on ws4_pvt_macro."""

import argparse
import json
from pathlib import Path

from .spice_pvt import run_case

# 15-point transistor-level verification matrix covering:
#   - Extreme corners (FF/RC0.8, TT/RC1.0, SS/RC1.2)
#   - Peak TT speed (1800 ps == pipe4)
#   - Intermediate ("between-corner") supplies & temperatures that broke LUT/sensor calibration
#   - Skewed P/N corners (FS, SF)
#   - Differential +-25 mV Vth OCV (worst setup and worst hold)
#   - Single fixed slow clock (10 ns) across FF, TT, and SS (zero upper bound on T!)
#   - Dynamic mid-burst frequency change / clock pause (2400 -> 7200 -> 2400 ps)
SUITE = [
    dict(name="ff_fast",     n_corner="ff", p_corner="ff", vdd=1.95, temp_c=-40, rc_scale=0.8, ocv_dvth=0.0,    periods_ps=1500.0),
    dict(name="tt_sta",      n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="tt_fast",     n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=1800.0),
    dict(name="ss_fast",     n_corner="ss", p_corner="ss", vdd=1.40, temp_c=-40, rc_scale=1.2, ocv_dvth=0.0,    periods_ps=10000.0),
    dict(name="tt_1v75",     n_corner="tt", p_corner="tt", vdd=1.75, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="tt_1v85",     n_corner="tt", p_corner="tt", vdd=1.85, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="tt_100c",     n_corner="tt", p_corner="tt", vdd=1.80, temp_c=100, rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="ff_1v85",     n_corner="ff", p_corner="ff", vdd=1.85, temp_c=-40, rc_scale=1.0, ocv_dvth=0.0,    periods_ps=1800.0),
    dict(name="ss_1v52",     n_corner="ss", p_corner="ss", vdd=1.52, temp_c=-40, rc_scale=1.0, ocv_dvth=0.0,    periods_ps=7200.0),
    dict(name="fs_skew",     n_corner="ff", p_corner="ss", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="sf_skew",     n_corner="ss", p_corner="ff", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="ocv_setup",   n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=+0.025, periods_ps=2400.0),
    dict(name="ocv_hold",    n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=-0.025, periods_ps=2600.0),
    dict(name="ff_fixed10ns",n_corner="ff", p_corner="ff", vdd=1.95, temp_c=-40, rc_scale=0.8, ocv_dvth=0.0,    periods_ps=10000.0),
    dict(name="tt_varfreq",  n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,
         periods_ps=[2400.0]*6 + [7200.0]*4 + [2400.0]*6),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macro", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--only", nargs="+")
    args = parser.parse_args()
    macro = args.macro.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    cases = [c for c in SUITE if not args.only or c["name"] in args.only]
    results = {}
    for spec in cases:
        name = spec["name"]
        kw = {k: v for k, v in spec.items() if k != "name"}
        res = run_case(macro, out / name, **kw)
        results[name] = res
        (out / "suite.json").write_text(json.dumps(results, indent=2) + "\n")

    passed = sum(1 for r in results.values() if r["verdict"] == "pass")
    print(f"\n=== NGSPICE PVT SUITE SUMMARY: {passed}/{len(results)} PASSED ===", flush=True)
    if passed != len(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
