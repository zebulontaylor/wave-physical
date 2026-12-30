"""Price an individual FEC function at a stated useful output period."""

import argparse
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from pareto.stream.compare import bundles, completions, describe, lane, leaders, provision, read, require


def eligible(info, tag):
    """Recompute the launch, register, pulse and observed-activity requirements."""
    row = info["tradeoff"][tag]
    power, gate, launch = row["power"], row["gate"], row["input"]
    widths = info["stage_widths"]
    t = row["period_ps"]
    n = gate["checked"]
    return (t > 0 and t % 2 == 0 and row["capture_ps"] == (len(widths)-1)*t
            and row["setup_ps"] <= t - 5 - math.ceil(t/1000)
            and row["pulse_ps"] <= t - 2*(5 + math.ceil(t/2000)) and row["hold_slack_ps"] >= 0
            and launch["period_ps"] == t and launch["passed"] and launch["checked_edges"] == 2*widths[0]
            and (launch["uncertainty_ps"],launch["jitter_ps"],launch["drift_ppm"]) == (20,5,1000)
            and all(launch["worst"][p][p+"_slack_fs"] > 0 for p in ("setup","hold"))
            and info["annotation"][tag]["flops"] == sum(widths)
            and gate["passed"] and n == 10000 and gate["other_epoch_mismatches"] > 0
            and gate["depth"] == len(widths)-1
            and [(s["stage"],s["flops"],s["captures"]) for s in gate["middle"]] ==
                [(i,w,n*w) for i,w in enumerate(widths[1:-1],1)]
            and all(s[k]["slack_fs"] >= 0 for s in gate["middle"] for k in ("setup","hold"))
            and info["activity_window"] == [4 if "pow15" in info["top"] or len(widths) == 5 else 3,8]
            and info["useful_results"] == 8-info["activity_window"][0]
            and info["output_load_ff"] == 6 and info["input_slew_ps"] == 48
            and power["drivers_cross_checked"] >= sum(widths)
            and math.isclose(t*power["total_w"],power["pj_per_result"]))


def controls():
    groups = {}
    for path in sorted(HERE.glob("*d[124]*.json")):
        match = re.fullmatch(r"(fec4|fec8|pow3|pow15)d([124])[ab]?",path.stem)
        if not match:
            continue
        info = read(path)
        require(info["trial"] == path.stem and len(info["stage_widths"]) == int(match[2])+1,
                f"wrong label {path}")
        for tag,row in info["tradeoff"].items():
            require(eligible(info,tag), f"invalid gate data {path} {tag}")
            p = lane(path.stem,info["area_um2"],row["period_ps"],row["gate"]["depth"])
            p["liberty_pj"] = row["power"]["pj_per_result"]
            groups.setdefault(match[1],{}).setdefault(tag,[]).append(p)
    return groups


def benchmark(points, period, k, area):
    """Compare unrestricted streams and a batch ready to issue on edge zero."""
    result = provision(points,period)
    best = leaders(points)["density"]
    result.update(density_limit_ps=best["area_period"]/area,
                  density_source=best["name"], requested_area_um2=area,
                  mixed_area_ratio=area/result["mixed"]["area_um2"])
    # For finite work, compare last capture edges. A readout delay is separate.
    options = list(bundles(points,area))
    result["batches"] = {}
    for count in (8,68):
        deadline = (count - 1 + k) * period
        stats = dict(capture_ps=deadline,active_edges=count+k)
        if options:
            last, _, bundle = min(((list(completions(b[0],count))[-1],b[1],b) for b in options),
                                  key=lambda x:x[:2])
            stats.update(registered_capture_ps=last,registered=describe(bundle))
        result["batches"][count] = stats
    return result


def compare():
    data = controls()
    out = {kind:{tag:dict(points=pts,**leaders(pts)) for tag,pts in rows.items()}
           for kind,rows in data.items()}
    candidates = {}
    for name,s in read(ROOT/"surfing/fec/summary.json").items():
        kind = s["design"]["top"].removesuffix("_wave").removeprefix("fec_")
        if kind not in data or not s["selected"]:
            continue
        sel = s["selected"]
        passed = bool(s["verified"] and s["trials"]["holdout"]["qualified"])
        # A training clock is a target only, even if the nominal trial passed.
        p = benchmark(data[kind]["tt"],sel["period_ps"],sel["cycles"],s["design"]["cell_area_um2"])
        candidates[name] = dict(kind=kind, coupled=s["coupled"], holdout_passed=passed,
                                schedule_sha256=s["schedule_sha256"],**p)
    return dict(registered=out,tt_targets=candidates)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json",action="store_true")
    args = parser.parse_args()
    comparison = compare()
    if args.json:
        print(json.dumps(comparison,indent=2))
    else:
        for kind,row in comparison["registered"].items():
            for tag,r in row.items():
                print(kind,tag,"rate",r["rate"]["name"],r["rate"]["period_ps"],"ps",
                      "density",r["density"]["name"],r["density"]["area_period"],"µm² ps")
        for name,row in comparison["tt_targets"].items():
            print(name,"target",row["period_ps"],"ps, density ceiling",round(row["density_limit_ps"],2),
                  "ps, matched area",row["mixed"]["area_um2"],"µm²",row["mixed"]["lanes"])
