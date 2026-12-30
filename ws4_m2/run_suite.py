"""Run the full across-corner and between-corner coupled-RC ngspice suite on ws4_m2_cluster."""

import argparse
import json
from pathlib import Path

from .spice_cluster import run_case

# 14-point transistor-level verification matrix covering:
#   - Extreme corners (FF 1.95V -40C RC0.8, TT 1.80V 25C RC1.0, SS 1.40V -40C RC1.2)
#   - Peak TT speed (1800 ps == pipe4) AND upper-band TT (3600 ps -> 2.0x proven operating band!)
#   - Intermediate ("between-corner") supplies & temperatures: TT 1.75V/1.85V/100C, FF 1.85V, SS 1.52V
#   - Skewed P/N corners: FS (nfet=ff, pfet=ss), SF (nfet=ss, pfet=ff)
#   - Differential +-25 mV Vth OCV (worst setup and worst hold)
#   - Mid-burst live frequency ramp inside the M=2 capture band (2000 <-> 3600 ps)
SUITE = [
    dict(name="ff_fast",    n_corner="ff", p_corner="ff", vdd=1.95, temp_c=-40, rc_scale=0.8, ocv_dvth=0.0,    periods_ps=1500.0),
    dict(name="tt_fast",    n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=1800.0),
    dict(name="tt_sta",     n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="tt_slow",    n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=3600.0),
    dict(name="ss_fast",    n_corner="ss", p_corner="ss", vdd=1.40, temp_c=-40, rc_scale=1.2, ocv_dvth=0.0,    periods_ps=12000.0),
    dict(name="tt_1v75",    n_corner="tt", p_corner="tt", vdd=1.75, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="tt_1v85",    n_corner="tt", p_corner="tt", vdd=1.85, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="tt_100c",    n_corner="tt", p_corner="tt", vdd=1.80, temp_c=100, rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="ff_1v85",    n_corner="ff", p_corner="ff", vdd=1.85, temp_c=-40, rc_scale=1.0, ocv_dvth=0.0,    periods_ps=1800.0),
    dict(name="ss_1v52",    n_corner="ss", p_corner="ss", vdd=1.52, temp_c=-40, rc_scale=1.0, ocv_dvth=0.0,    periods_ps=7200.0),
    dict(name="fs_skew",    n_corner="ff", p_corner="ss", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="sf_skew",    n_corner="ss", p_corner="ff", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,    periods_ps=2400.0),
    dict(name="ocv_setup",  n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=+0.025, periods_ps=2400.0),
    dict(name="ocv_hold",   n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=-0.025, periods_ps=2600.0),
    dict(name="tt_varfreq", n_corner="tt", p_corner="tt", vdd=1.80, temp_c=25,  rc_scale=1.0, ocv_dvth=0.0,
         periods_ps=[2000.0]*6 + [3600.0]*4 + [2000.0]*6),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--only", nargs="+")
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    cases = [c for c in SUITE if not args.only or c["name"] in args.only]
    results = {}
    for spec in cases:
        name = spec["name"]
        kw = {k: v for k, v in spec.items() if k != "name"}
        res = run_case(root, out / name, **kw)
        results[name] = res
        (out / "suite.json").write_text(json.dumps(results, indent=2) + "\n")

    passed = sum(1 for r in results.values() if r["verdict"] == "pass")
    print(f"\n=== WS4_M2 CLUSTER NGSPICE PVT SUITE SUMMARY: {passed}/{len(results)} PASSED ===", flush=True)
    if passed != len(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
