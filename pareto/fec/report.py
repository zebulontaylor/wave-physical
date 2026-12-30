"""Recheck CAE gate logs and estimate energy for the common occupied intervals."""

import argparse
import os
from pathlib import Path
import re

from check import counters, check
from prepare import HERE, ROOT, END, FIRST, activity, trial, screen, require, read, loaded, window_start
from power.recount import power_summary, VOLTAGES


def power(work, cells, info, route, lib, corner, period, values):
    work.mkdir(parents=True, exist_ok=True)
    cycles = END - window_start(info)
    (work/"power.tcl").write_text(loaded((ROOT/"power/report.tcl").read_text()))
    with (work/"activity.tcl").open("w") as fp:
        for name,(count,duty) in values.items():
            if name != "clk":
                flag = "-pins" if "/" in name else "-input_ports"
                print(f"set_power_activity {flag} {{{name}}} -activity {count/cycles} -duty {duty}",file=fp)
    screen.run(["sta","-threads","1","-no_init","-exit","power.tcl"],work,"sta.log",
               LIB=str(lib),NETLIST=str(route/"routed.v"),PARASITICS=str(route/"routed.spef"),
               TOP=info["top"],PERIOD_PS=str(period))
    require("Warning:" not in (work/"sta.log").read_text(),"STA warning")
    screen.check_annotation(work/"parasitics.rpt")
    present, absent = (work/"coverage.rpt").read_text().split("Unannotated pins:")
    require(set(re.findall(r"^\s*user (\S+)",present,re.M)) == values.keys()-{"clk"}
            and set(absent.split()) == {"clk"} | {cells[c][1]["Q"] for c in info["captures"]},
            "bad activity coverage")
    return power_summary(work,values,cycles,period,VOLTAGES[corner])


def report(folder,logs):
    info = read(folder/"manifest.json")
    route = ROOT/info["route"]
    layout = read(route/"trial.json")
    require(screen.digest(route/"trial.json") == info["trial_sha256"],"stale trial")
    for name in ("routed.v","routed.spef","equivalence.json"):
        require(screen.digest(route/name) == layout["sha256"][name],"changed "+name)
    require(layout["sha256"]["routed.v"] == info["sha256"]["routed.v"],"staged netlist changed")
    proof = read(route/"equivalence.json")
    require(proof["equivalent"] and proof["registers"] == sum(info["depth"]["stage_widths"]),
            "missing routed equivalence")
    summary = (logs/"summary.log").read_text().splitlines()
    require("Regression exit code 0" in summary and
            summary[-1] == "Log transfer exit code 0, validation exit code 0" and
            all((logs/file).is_file() for file in ("inputs.sha256","checks.sha256")), "incomplete CAE run")
    original = read(logs/"fec_checks.json")
    check(folder,logs)
    require(read(logs/"fec_checks.json") == original,"stale receiver checks")
    cells = trial.inventory((folder/"routed.v").read_text())
    n = len(info["launches"])
    out = {key:info[key] for key in ("top","trial","area_um2","clock_buffers","dummy_loads",
                                      "trial_sha256","sha256","annotation","tradeoff")}
    out.update(stage_widths=info["depth"]["stage_widths"], tools=layout["tools"],
               log_directory=logs.name,gate_directory=folder.name,
               summary_sha256=screen.digest(logs/"summary.log"),
               activity_window=[window_start(info)-FIRST,END-FIRST], useful_results=END-window_start(info),
               output_load_ff=6,input_slew_ps=48)
    out.update(route_sha256=layout["sha256"],route_equivalent=proof["equivalent"],
               checks_sha256=screen.digest(logs/"fec_checks.json"))
    for corner in screen.CORNERS:
        tag = corner[:2]
        if tag in info.get("excluded",{}):
            out["excluded"] = info["excluded"]
            continue
        row = out["tradeoff"][tag]
        lib = Path(os.environ["SKY130HD"]).resolve()/f"{screen.PREFIX}{corner}.lib"
        require(screen.digest(lib) == layout["sha256"][lib.name],"different library")
        t = row["period_ps"]
        path = logs/f"{tag}_{t}_power.log"
        values = counters(path,activity.pins(cells,info),t,window_start(info))
        work = ROOT/"build/pareto/fec"/folder.name/tag
        energy = power(work,cells,info,route,lib,corner,t,values)
        gate = original[tag]
        row.update(gate={k:gate[k] for k in ("activity_sha256","log_sha256","checked","middle",
                                              "depth","passed","other_epoch_mismatches")},
                   power=energy,results_per_ns=1000/t,input_bits_per_ns=1000*n/t,
                   estimate_sha256={p:screen.digest(work/p) for p in
                                    ("activity.tcl","instances.rpt","power.rpt","caps.tsv")})
        row["gate"]["captures"] = [pin["captures"] for pin in gate["pins"].values()]
        print(tag,round(energy["pj_per_result"],4),"pJ/result")
    screen.dump(HERE/(info["trial"]+".json"),out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("label")
    p.add_argument("logs",type=Path)
    args = p.parse_args()
    report(ROOT/"build/gate"/args.label,args.logs)
