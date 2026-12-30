"""Map the eight-position correction stream once and time the same gates at three cell corners."""

import argparse
import csv
from hashlib import sha256
import math
import subprocess
from collections import Counter
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build/pareto/fec_eval"
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT.parent / "wave-array/surfing/fec")]
import screen
from eval.generate import chien, corrector
import local


def sources(mode):
    fixture = (HERE / "fixture.sv").read_text()
    if mode == "local":
        fixture = fixture.replace("key_failed_q ? 160'd1 : locator_q", "locator_q")
        fixture = fixture.replace(".evaluator(key_failed_q ? 150'd0 : evaluator_q)",
                                  ".evaluator(evaluator_q), .key_failed(key_failed_q)")
        fixture = fixture[fixture.index("module fixture"):]
    return {"fixture.sv": fixture,
            "fec_chien.sv": (chien().split("module fec_chien_pipe")[0] + local.chien_pipe()) if mode == "local" else chien(),
            "fec_eval.sv": local.local_eval() if mode == "local" else corrector()}


def synthesize(folder, mode, lib):
    folder.mkdir(exist_ok=True, parents=True)
    files = sources(mode)
    for name, data in files.items():
        (folder / name).write_text(data)
    (folder / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 6.0\n")
    first = f"""read_verilog -sv {' '.join(files)}
chparam -set PIPELINED {int(not mode.startswith('single'))} fixture
synth -top fixture -flatten -noabc
dfflibmap -liberty "{lib}"
"""
    if mode == "local":
        (folder / "split.ys").write_text(first + f'read_liberty -lib -ignore_miss_func "{lib}"\nwrite_json logic.json\n')
        screen.run(["yosys", "split.ys"], folder, "split.log")
        local.replicate(folder)
        local.verify_replication(folder)
        first = 'read_json split.json\n'
    avoid = ""
    if mode in ("local", "pipe2", "single2"):
        avoid = " -dont_use sky130_fd_sc_hd__xnor3_* -dont_use sky130_fd_sc_hd__xor3_*"
    (folder / "map.ys").write_text(first + f"""abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{lib}"{avoid} -constr abc.constr
clean -purge
delete t:$scopeinfo
rename -hide c:*
rename -enumerate
write_verilog -noattr -noexpr mapped.v
read_liberty -lib -ignore_miss_func "{lib}"
check -assert
tee -o stats.json stat -json -liberty "{lib}"
write_json mapped.json
""")
    screen.run(["yosys", "map.ys"], folder, "yosys.log")


def measure(folder, libs):
    source = (ROOT / "scripts/measure.tcl").read_text()
    source = source.replace("set_clock_transition 0.1", "set_clock_transition 0.048")
    source = source.replace("report_checks -path_delay",
                            "set_load 0.006 [all_outputs]\nset_input_transition 0.048 [all_inputs]\n"
                            "report_checks -fields {fanout cap slew} -path_delay")
    (folder / "measure.tcl").write_text(source)
    for tag, lib in libs.items():
        work = folder / tag
        work.mkdir(exist_ok=True)
        screen.run(["sta", "-threads", "1", "-no_init", "-exit", "../measure.tcl"], work, "sta.log",
                   LIB=str(lib), NETLIST=str(folder / "mapped.v"), TOP="fixture",
                   INTERNAL="0", PARASITICS="")
        if "Warning:" in (work / "sta.log").read_text():
            raise ValueError(f"STA warning in {work}")
        print(folder.name, tag, flush=True)


def libraries():
    directory = Path(os.environ["SKY130HD"]).resolve()
    return {c[:2]: directory / (screen.PREFIX + c + ".lib") for c in screen.CORNERS}


def role(names):
    """Use surviving RTL wire names, including aliases introduced by flop sharing."""
    for src, group in (("in_valid", "in_valid"), ("evaluate.rst", "reset"), ("key_failed", "key_failed"),
                       ("coefficients", "key"), ("evaluate.first", "key"), ("locator", "key"), ("evaluator", "key"), ("kernel.data_q", "launch"),
                       ("kernel.data", "state"), ("kernel.mid", "mid"), ("m0.lhs", "values"),
                       (".even", "values"), (".omega", "values"), ("root_count", "count"),
                       ("evaluate.load", "load"), ("evaluate.hi", "count"), ("evaluate.lo", "count"), ("evaluate.pair", "count"),
                       ("delta", "delta"), ("failed_q", "failed_q"), ("evaluate.bad", "bad"),
                       (".roots", "roots"), (".invalid", "invalid"), ("evaluate.phase", "control"),
                       ("evaluate.seed", "seed"), ("evaluate.discard", "discard"),
                       ("evaluate.active", "control"), ("evaluate.left", "control"),
                       ("evaluate.valid", "control")):
        if any(src in name for name in names):
            return group
    for i in range(5):
        if any(f".m{i}.product" in name for name in names):
            return f"m{i}.product"
        if any(f".m{i}." in name for name in names):
            return f"m{i}.operand"
    if any(".lane." in name for name in names):
        return "lane"
    raise ValueError(f"unclassified register: {names}")


def inventory(folder):
    mod = json.loads((folder / "mapped.json").read_text())["modules"]["fixture"]
    copies = json.loads((folder / "copies.json").read_text()) if folder.name == "local" else {}
    groups, pins, clocks = {}, set(), set()
    inputs = {b for v in mod["ports"].values() if v["direction"] == "input" for b in v["bits"]}
    names, fanout = {}, Counter()
    for name, net in mod["netnames"].items():
        if not name.startswith("_"):
            for bit in net["bits"]:
                names.setdefault(bit, set()).add(copies.get(name, name))
    regs, loads = {}, Counter()
    for name, cell in mod["cells"].items():
        ports = cell["connections"]
        for pin, signal in ports.items():
            if pin != "CLK" and cell["port_directions"][pin] == "input":
                fanout[signal[0]] += 1
        if "CLK" not in ports:
            continue
        if set(ports) - {"CLK", "D", "Q", "DE"} or ports["CLK"] != mod["ports"]["clk"]["bits"]:
            raise ValueError(f"unexpected register {name}")
        regs[name] = ports["Q"][0]
        groups[name] = role(names[regs[name]])
        clocks.add(name + "/CLK")
        if ports["D"][0] in inputs:
            loads[groups[name]] += 1
        else:
            pins.add(name + "/D")
        if "DE" in ports:
            pins.add(name + "/DE")
    if len(clocks) != len(groups) or loads != {"key": 310, "key_failed": 1, "in_valid": 1, "reset": 1}:
        raise ValueError(f"unexpected key register count {loads}")
    for i in range(5):
        if list(groups.values()).count(f"m{i}.product") != 8*19:
            raise ValueError(f"missing m{i} products")
    hottest = {label: max(fanout[regs[n]] for n in regs if groups[n] == label)
               for label in sorted(set(groups.values()))}
    return groups, pins, clocks, loads, hottest


def analyze(folder, groups, pins, clocks):
    paths = folder / "paths.tsv"
    bounds = screen.endpoints(paths, pins)
    setup = max(p["late_ps"] + p["setup_ps"] + 20 for p in bounds)
    hold = min(p["early_ps"] - p["hold_ps"] - 20 for p in bounds)
    width = screen.check_pulses(folder / "pulse.rpt", clocks, 20)["min_period_ps"]
    if hold < 0 or (folder / "limits.rpt").read_text().strip():
        raise ValueError(f"hold or electrical failure at {folder}")
    stages = {}
    with paths.open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if row["sense"] != "max":
                continue
            key = groups[row["pin"].split("/")[0]]
            start = groups[row["launch"].split("/")[0]]
            if key == "state":
                key += "." + start
            delay = round(10020 - float(row["slack_ps"]), 3)
            if key not in stages or delay > stages[key]["ps"]:
                stages[key] = dict(ps=delay, source=start, pin=row["pin"])
    worst = max(stages, key=lambda k: stages[k]["ps"])
    period = max(setup, width)
    return dict(setup_ps=setup, hold_slack_ps=hold, clock_floor_ps=width, period_ps=period,
                electrical_violations=0,
                worst=worst, mbps_per_engine=round(80000000/period, 2),
                target_engines=math.ceil(850000*period/80000000), stages=stages)


def summarize(folder, libs):
    groups, pins, clocks, loads, hottest = inventory(folder)
    stats = json.loads((folder / "stats.json").read_text())["design"]
    cells = stats["num_cells_by_type"]
    buffers = sum(count for key, count in cells.items() if "buf_" in key)
    copies = local.verify_replication(folder) if folder.name == "local" else 0
    if folder.name in ("single2", "pipe2", "local"):
        if any("xor3_" in name or "xnor3_" in name for name in cells):
            raise ValueError("unexpected three-input parity gate")
    first = {"single": 18, "pipe": 19, "local": 20}[folder.name.removesuffix("2")]
    stages = {tag: analyze(folder / tag, groups, pins, clocks) for tag in libs}
    return dict(first_edge=first, last_edge=first+67, key_interval=68, field_products=40,
                area_um2=stats["area"], sequential_um2=stats["sequential_area"],
                logic_um2=round(stats["area"] - stats["sequential_area"], 4),
                flops=len(clocks), extra_copies=copies, buffers=buffers, endpoints=len(pins),
                external_launches=dict(sorted(loads.items())), max_fanout=hottest,
                flop_count=dict(sorted(Counter(groups.values()).items())),
                corners=stages, sha256={p:screen.digest(folder / p) for p in
                                        (*sources(folder.name), "mapped.v", "measure.tcl")})


def standalone():
    """Namespace the same local RTL so it can co-exist with the original receiver."""
    rtl = sources("local")
    verilog = rtl["fec_chien.sv"] + "\n" + rtl["fec_eval.sv"]
    return verilog.replace("fec_chien", "fec_chien_local").replace("fec_eval", "fec_eval_local")


MODES = ("single", "pipe", "local", "single2", "pipe2")
CONDITIONS = dict(uncertainty_ps=20, slew_ps=48, load_ff=6, target_mhz=664.0625,
                  coded_gbps=850, lanes=8, fixture_flops=314, fixture_um2=6286.0288)


def archive(modes, libs):
    result = {name: summarize(BUILD / name, libs) for name in modes}
    result["environment"] = dict(
        yosys=subprocess.check_output(["yosys", "-V"], text=True).strip(),
        sta=subprocess.check_output(["sta", "-version"], text=True).strip(),
        libraries={path.name: screen.digest(path) for path in libs.values()},
        conditions=CONDITIONS, standalone_sha256=sha256(standalone().encode()).hexdigest())
    return result


def run():
    libs = libraries()
    for mode in MODES:
        folder = BUILD / mode
        synthesize(folder, mode, libs["tt"])
        measure(folder, libs)
    reports = archive(MODES, libs)
    check(reports)
    screen.dump(BUILD / "mapped.json", reports)
    print(BUILD / "mapped.json")


def check(results):
    env = results["environment"]
    if env["conditions"] != CONDITIONS or env["standalone_sha256"] != sha256(standalone().encode()).hexdigest():
        raise ValueError("changed constraints or RX source")
    if set(results) != {*MODES, "environment"}:
        raise ValueError("unexpected set of maps")
    for mode in MODES:
        row = results[mode]
        for name, data in sources(mode).items():
            if row["sha256"][name] != sha256(data.encode()).hexdigest():
                raise ValueError(f"{mode}: changed {name}")
        if row["field_products"] != 40 or row["key_interval"] != 68:
            raise ValueError(f"{mode}: wrong product count or initiation interval")
        if row["first_edge"] != (20 if mode == "local" else 18 if mode.startswith("single") else 19):
            raise ValueError(f"{mode}: wrong latency")
        if row["last_edge"] != row["first_edge"] + 67:
            raise ValueError(f"{mode}: wrong output length")
        counts = row["flop_count"]
        if (row["extra_copies"] != (159 if mode == "local" else 0)
                or sum(counts.values()) != row["flops"] or row["flops"] - 313 + 20 != row["endpoints"]
                or any(counts[f"m{i}.product"] != 152 for i in range(5))):
            raise ValueError(f"{mode}: invalid register inventory")
        if not math.isclose(row["area_um2"], row["sequential_um2"] + row["logic_um2"]):
            raise ValueError(f"{mode}: invalid area accounting")
        if set(row["corners"]) != {"tt", "ff", "ss"}:
            raise ValueError(f"{mode}: missing corner")
        for c in row["corners"].values():
            stages = c["stages"]
            ps = max(item["ps"] for item in stages.values())
            period = c["period_ps"]
            if (stages[c["worst"]]["ps"] != ps or not ps <= c["setup_ps"] <= ps + 2.001
                    or c["electrical_violations"] or c["hold_slack_ps"] < 0 or period != max(c["setup_ps"], c["clock_floor_ps"])
                    or c["mbps_per_engine"] != round(80000000/period, 2)
                    or c["target_engines"] != math.ceil(850000*period/80000000)):
                raise ValueError(f"{mode}: inconsistent timing or throughput")
    print("Checked correction source, register counts, latency, area and timing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--emit", type=Path, help="write fec_eval_local.sv for the RX bench")
    action.add_argument("--run", action="store_true", help="rebuild the maps and timing")
    action.add_argument("--check", action="store_true", help="check the saved results against the generators")
    args = parser.parse_args()
    if args.emit:
        args.emit.parent.mkdir(parents=True, exist_ok=True)
        args.emit.write_text(standalone())
        print(args.emit)
    elif args.run:
        run()
    else:
        check(json.loads((HERE / "mapped.json").read_text()))


if __name__ == "__main__":
    main()
