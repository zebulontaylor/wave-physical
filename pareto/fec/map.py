"""Screen the complete syndrome front end with an ideal clock before routing."""

import argparse
import csv
from pathlib import Path
import json
import os
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build/pareto/fec"
RTL = ROOT.parent / "wave-array/build/fec/syndrome"
sys.path.insert(0, str(ROOT / "scripts"))
import screen


def by_destination(work, groups):
    """Aggregate the worst signed requirements by receiver register bank."""
    rows = {}
    with (work/"paths.tsv").open() as fp:
        for row in csv.DictReader(fp, delimiter="\t"):
            cell, pin = row["pin"].split("/")
            dst = groups[cell] if pin == "D" else "enable"
            bank = rows.setdefault(dst,{})
            if row["sense"] == "max":
                key, x = "setup_ps", 10020 - float(row["slack_ps"])
            else:
                key, x = "hold_ps", float(row["slack_ps"]) - 20
            if (key not in bank or (x > bank[key] if key == "setup_ps" else x < bank[key])):
                bank[key] = x
                bank[key[:-3]+"_from"] = groups[row["launch"].split("/")[0]]
    for bank in rows.values():
        for k in ("setup_ps","hold_ps"):
            bank[k] = round(bank[k],3)
    return rows


def classify(module, regs):
    signals = {b:k.split(".")[-1] for k,v in module["netnames"].items()
               if not k.startswith("_") for b in v["bits"]}

    def group(k):
        if k.startswith("bank") and k[4:].isdigit():
            return "data_q"
        if k.startswith(("input_", "state_")):
            return k
        if k in ("result", "pending", "partial", "data_q", "mid"):
            return k
        if k.startswith("group"):
            return "group"
        return "control"
    return {n:group(signals.get(pins["Q"][0],"")) for n,pins in regs.items()}


def timing(folder, top, tt, regs, result, groups):
    template = (ROOT / "scripts/measure.tcl").read_text()
    template = template.replace("set_clock_transition 0.1", "set_clock_transition 0.048")
    template = template.replace("report_checks -path_delay", """set_load 0.006 [all_outputs]
set_input_transition 0.048 [all_inputs]
report_checks -path_delay""")
    endpoints = {n+"/"+pin for n,c in regs.items() for pin in c if pin not in ("CLK","Q")}
    clocks = {n+"/CLK" for n in regs}
    if top.startswith(("fec_stream","fec_fold")):
        # Isolate registered starts. Primary control inputs can arrive earlier.
        template = template[:template.index("        if {abs(1e9 *")] + template[template.index("        set row [list $name"):]
        # Force the data-to-data path even if valid or clear wins the control mux.
        template += """
set origins [get_pins {@FROM@}]
set destinations [get_pins {@TO@}]
report_checks -from $origins -to $destinations -path_delay max -digits 6 > feedback.rpt
set p [lindex [find_timing_paths -from $origins -to $destinations -path_delay max] 0]
set f [open feedback.txt w]
puts $f [expr {1e12 * ([$p data_arrival_time] - [$p target_clk_delay] + [$p margin])}]
close $f
""".replace("@FROM@", " ".join(n+"/CLK" for n in sorted(result))).replace(
            "@TO@", " ".join(n+"/D" for n in sorted(result)))
    (folder / "measure.tcl").write_text(template)
    rows = {}
    for corner in screen.CORNERS:
        work = folder / corner
        work.mkdir(exist_ok=True)
        screen.run(["sta", "-no_init", "-exit", "../measure.tcl"], work, "sta.log",
                   TOP=top, LIB=str(tt.parent / f"{screen.PREFIX}{corner}.lib"),
                   NETLIST=str(folder / "mapped.v"), PARASITICS="", INTERNAL="0")
        if "Warning:" in (work / "sta.log").read_text():
            raise ValueError(work)
        observed = {line.split()[0] for line in (work / "paths.tsv").read_text().splitlines()[1:]}
        if not observed <= endpoints:
            raise ValueError("unrecognized endpoints")
        pins = screen.endpoints(work / "paths.tsv", observed)
        setup = max(pins, key=lambda p: p["late_ps"] + p["setup_ps"])
        hold = min(p["early_ps"] - p["hold_ps"] - 20 for p in pins)
        pulse = screen.check_pulses(work / "pulse.rpt", clocks, 20)["min_period_ps"]
        row = dict(worst_endpoint=setup["name"], endpoints=len(observed),
                   setup_ps=setup["late_ps"] + setup["setup_ps"] + 20, hold_ps=hold,
                   pulse_ps=pulse, violations=bool((work/"limits.rpt").read_text().strip()))
        if top.startswith(("fec_stream","fec_fold")):
            row["feedback_ps"] = round(float((work/"feedback.txt").read_text()) + 20, 3)
        row["banks"] = by_destination(work, groups)
        rows[corner[:2]] = row
    return rows


def mapped(name, piped, sized=False, balanced=False):
    stripe = name.startswith("fec_fold") or name in ("fec_stream2","fec_stream4")
    stream = name == "fec_stream" or stripe
    top = name if stream else name + ("_pipe" if piped else "_wave")
    folder = (BUILD / "balanced" if balanced else BUILD) / (name + ("_d2" if piped else "_d1") + ("_sized" if sized else ""))
    folder.mkdir(exist_ok=True, parents=True)
    tt = Path(os.environ["SKY130HD"]).resolve() / (screen.PREFIX + screen.CORNERS[0] + ".lib")
    files = [RTL / (name + ".sv")]
    if stream:
        if stripe:
            files = [RTL.parent / "fold" / f"fec_stripe{name[-1]}.sv"]
            setup = f'read_verilog -sv -DSKY130_FOLD "{files[0]}"\nread_liberty -lib -ignore_miss_func "{tt}"'
            if name.startswith("fec_stream"):
                files.append((RTL.parent/"balanced" if balanced else RTL)/"fec8x30.sv")
                setup += f'\nread_verilog -sv -DSKY130_FOLD "{files[1]}"\nchparam -set PIPELINED {int(piped)} {top}'
        else:
            files.insert(0, RTL / "fec8x30.sv")
            setup = f'read_verilog -sv "{files[0]}" "{files[1]}"\nchparam -set PIPELINED {int(piped)} fec_stream'
        reread = "" if stripe else f'read_liberty -lib -ignore_miss_func "{tt}"'

        (folder/"abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 6.0\n")
        constraint = "-constr abc.constr" if sized else ""
        (folder/"map.ys").write_text(f'''{setup}
synth -top {top} -flatten -noabc
dfflibmap -liberty "{tt}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{tt}" {constraint}
clean -purge
delete t:$scopeinfo
rename -hide c:*
rename -enumerate
write_verilog -noattr -noexpr mapped.v
{reread}
check -assert
tee -o stats.json stat -json -liberty "{tt}"
write_json mapped.json
''')
        screen.run(["yosys", "map.ys"], folder, "yosys.log")
    else:
        screen.synthesize(folder, top, files[0], tt)
    module = json.loads((folder/"mapped.json").read_text())["modules"][top]
    stats, = json.loads((folder/"stats.json").read_text())["modules"].values()
    regs = {n:c["connections"] for n,c in module["cells"].items() if "CLK" in c["connections"] and "Q" in c["connections"]}
    outputs = set(module["ports"]["result"]["bits"])
    result = [n for n,c in regs.items() if c["Q"][0] in outputs]
    if len(result) != len(outputs):
        raise ValueError("wrong output width")
    if stripe:
        extra = {b for name, v in module["netnames"].items() if name.split(".")[-1].startswith("state_") for b in v["bits"]}
        result += [n for n,c in regs.items() if c["Q"][0] in extra]
        if len(result) <= 300:
            raise ValueError("missing feedback registers")
    rows = timing(folder, top, tt, regs, result, classify(module, regs))
    depth = 1 + int(piped) + int(stream)
    if stripe:
        depth = {"2": 3,"4": 4}[name[-1]]
        if name.startswith("fec_stream"):
            depth += 2 + int(piped)
    return dict(top=top, depth=depth, flops=len(regs), area_um2=stats["area"],
                corners=rows, rtl_sha256={p.name:screen.digest(p) for p in files},
                mapped_sha256=screen.digest(folder/"mapped.v"))


def verify_sources():
    for basename in ("mapped","combined","balanced","fold"):
        data = json.loads((HERE / f"{basename}.json").read_text())
        records = [data] if "top" in data else data.values()
        for row in records:
            for name,digest in row["rtl_sha256"].items():
                folder = RTL
                if name.startswith("fec_stripe"):
                    folder = RTL.parent / "fold"
                elif basename == "balanced":
                    folder = RTL.parent / "balanced"
                if screen.digest(folder / name) != digest:
                    raise ValueError(f"stale {basename} timing for {folder/name}")
        print("Checked",basename)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    for key in ("fold","combined","balanced","check"):
        mode.add_argument("--"+key,action="store_true")
    args = parser.parse_args()
    if args.check:
        verify_sources()
        raise SystemExit(0)
    if args.combined or args.balanced:
        name = "balanced" if args.balanced else "combined"
        row = mapped("fec_stream2",True,True,args.balanced)
        screen.dump(HERE/f"{name}.json",row)
        print(name,row["area_um2"],row["corners"]["tt"]["setup_ps"])
    else:
        records = {}
        if args.fold:
            for variant in ("fec_fold2","fec_fold4"):
                records[variant] = mapped(variant,False,True)
        else:
            for module in ("fec_stream","fec8x30"):
                for pipe in (True,False):
                    records[module + ("_d2" if pipe else "_d1")] = mapped(module,pipe)
            records["fec_stream_d2_sized"] = mapped("fec_stream",True,True)
        screen.dump(HERE/("fold.json" if args.fold else "mapped.json"),records)
        for name,row in records.items():
            print(name,row["area_um2"],row["corners"]["tt"]["setup_ps"])
