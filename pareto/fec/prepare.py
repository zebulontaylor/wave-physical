"""Generate loaded, extracted SDFs and a guarded registered FEC test."""

import argparse
from pathlib import Path
import math
import os
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARRAY = ROOT.parent / "wave-array"
sys.path[:0] = [str(ROOT), str(HERE.parent/"gate")]
from preflight import require, read
from prepare_depth import middle
from gate import launch, trial
from gate.check import clock_insertions
from power import activity
import screen
import mux

SLEW = "0.048"
LOAD = "0.006"
FIRST = 170
END = FIRST + 8
WORDS = 10000


sys.path.insert(0, str(ARRAY/"surfing/fec"))
from bench.run import words, evaluate, unpack
from reference.rs544 import mul


def vectors(n, top=None):
    if n == 10:
        from random import Random
        exponent = int(top.split("_")[1][3:])
        name = f"fec_pow{exponent}_wave"
        # Cover every input value outside the measured interval.
        rng = Random(0x544514)
        data = [rng.randrange(1024) for _ in range(WORDS)]
        data[1024:2048] = range(1024)

        def advance(x):
            y = 1
            for _ in range(exponent):
                y = mul(y,x)
            return y
        data[FIRST:END] = [int(line.split()[0],16) for line in
                           (ROOT/f"surfing/fec/{name}/holdout.hex").read_text().splitlines()]
        values = [(x,advance(x)) for x in data]
    else:
        name = f"fec{n//10}_wave"
        values = [(x % (1<<n),evaluate(unpack(x,n//10),17)) for x in words(True)][:WORDS]
    expected = (ROOT / f"surfing/fec/{name}/holdout.hex").read_text().splitlines()
    require(len(values) == WORDS and values[FIRST:END] ==
            [tuple(int(x, 16) for x in row.split()) for row in expected], "different holdout")
    values[END:END+3] = [values[END-1]] * 3
    return values


def window_start(info):
    return FIRST + (4 if info["top"].startswith("fec_pow15_") or len(info["depth"]["stage_widths"]) == 5 else 3)


def depths(info, cells, k):
    """All operands arriving at a sequential boundary must have the same age."""
    from functools import lru_cache
    sources = {net:name for name,(_,pins) in cells.items()
               for pin,net in pins.items() if pin in ("X","Y","Q")}

    @lru_cache(None)
    def age(name):
        if name in info["launches"]:
            return 0
        _,pins = cells[name]
        inputs = {age(sources[net]) for p,net in pins.items() if p not in ("X","Y","Q","CLK")}
        require(len(inputs) == 1,"register age mismatch at "+name)
        return inputs.pop() + int("Q" in pins)
    require(all(age(name) == k for name in info["captures"]), "wrong capture index")
    ids = [age(name) for name in info["middles"]]
    require(set(ids) == set(range(1,k)), "wrong midpoint depths")
    return dict(stage_widths=[len(info["launches"])] + [ids.count(i) for i in range(1,k)] +
                [len(info["captures"])], middle_stages=ids)


def bench(name, info, timing, cells):
    # The FEC8 port is wider than the general custom gate bench's 64-bit API.
    values = dict(TOP=info["top"], CLOCK=trial.CLOCK, SETUP=trial.SETUP,
                  ANNOTATIONS=trial.ANNOTATIONS.replace("@TRIAL@", name),
                  FINISH="wait (&mid_done);" if info["middles"] else "",
                  INPUT_BITS=len(info["launches"]), OUTPUT_BITS=len(info["captures"]),
                  PORTS=".data(data), .result(result)", SEED="", FUNCTIONS="",
                  STATE="logic [N+M-1:0] vectors [0:Words-1];",
                  STIMULUS=f'''$readmemh("../gate/{name}/vectors.hex", vectors);
        for (int i = 0; i < Words; i++) begin
            if ($isunknown(vectors[i])) $fatal(1, "Missing vector %0d", i);
            {{answers[i], stream[i]}} = vectors[i];
        end''')
    for bank, key in (("launches", "LAUNCH"), ("captures", "CAPTURE")):
        for pin in ("CLK", "D", "Q"):
            values[key+"_"+pin] = "{" + ", ".join(f"dut.{inst}.{pin}" for inst in reversed(info[bank])) + "}"
    base = (ROOT / "gate/stream_tb.sv.in").read_text()
    source = re.sub(r"@(\w+)@", lambda m: str(values[m[1]]), base)
    if len(info["depth"]["stage_widths"]) > 3:
        source = (source.replace("(latency != 1 && latency != 2)", "(latency != 4)")
                  .replace("if (i >= 2 && i < Words)", "if (i-latency < Words-2)")
                  .replace("wrong_index[j][i] = result[j] !== answers[i-(3-latency)][j];",
                           "wrong_index[j][i-latency] = result[j] !== answers[i-latency+1][j];"))
    if info["middles"]:
        mark = source.index("    initial begin\n        bit [Words-1:0] mismatches")
        source = source[:mark] + middle(info, timing) + source[mark:]
    # Begin one fs before the common occupied window and stop before drain.
    first = window_start(info)
    source = activity.instrument(source, cells, info)
    a, b = source.index("        // Start after"), source.index("        if ($isunknown(probes))")
    source = source[:a] + f"        repeat ({first}) @(posedge clk);\n        #(period_ps - 0.001);\n" + source[b:]
    return (source.replace("((Words - 4) * period_ps)", f"({END - first} * period_ps)")
            .replace('"power.log"', '{prefix, "_power.log"}')
            .replace('"power_q.log"', '{prefix, "_power_q.log"}'))


def loaded(template):
    require(template.count("set_input_transition 0.1 [get_ports clk]") +
            template.count("set_input_transition 0.1 [get_ports $clock_port]") == 1, "changed STA template")
    return re.sub(r"set_input_transition 0\.1 \[get_ports [^\]]+\]",
                  f"set_input_transition {SLEW} [all_inputs]\n    set_load {LOAD} [all_outputs]", template)


def choose(setup, pulse, checks, clocks, anchor):
    # Allow a 5 ps source error plus 1000 ppm, rounded separately per half period.
    t = 2 * math.ceil(max(setup, pulse)/2)
    while t <= 100000:
        margins = launch.margins(checks, clocks, anchor, t, 20, 5, 1000)
        if (t - 5 - math.ceil(t/1000) >= setup and t - 2*(5 + math.ceil(t/2000)) >= pulse
                and margins["passed"]):
            return margins
        t += 2
    raise ValueError("no supported source code")


def prepare(design, label):
    require(re.fullmatch("(?:fec[48]|pow3|pow15)d[124][ab]?", design) and re.fullmatch(r"\w+", label), "invalid trial")
    folder = ROOT / "build/gate" / label
    folder.mkdir(exist_ok=False, parents=True)
    route, = (ROOT/"build/trials"/design/"route").glob("fec*")
    layout = read(route/"trial.json")
    n, m, mids = layout["bits"]
    k = int(design.rstrip("ab")[-1])
    require(n in (10, 40, 80) and m == 10 and (k == 1) == (mids == 0), "unexpected FEC interface")
    net = route / "routed.v"
    parasitics = route / "routed.spef"
    for f in (net, parasitics, route/"equivalence.json"):
        require(screen.digest(f) == layout["sha256"][f.name], "changed routed trial")
    cells = trial.inventory(net.read_text())
    info = trial.interface(layout["top"], cells, dict(launch=[["data", n]], capture=[["result", m]]))
    require(len(info["middles"]) == mids, "middle bank changed")
    info.update(annotation={}, tradeoff={}, trial=design, area_um2=layout["area_um2"],
                clock_buffers=layout["clock_buffers"], dummy_loads=layout["clock_dummy_loads"],
                trial_sha256=screen.digest(route/"trial.json"), route=str(route.relative_to(ROOT)),
                depth=depths(info,cells,k))
    (folder/"vectors.hex").write_text("".join(f"{((y<<n)|x):0{(n+m+3)//4}x}\n" for x,y in vectors(n,info["top"])))
    (folder/"routed.v").write_bytes(net.read_bytes())
    script = loaded((ROOT/"scripts/measure.tcl").read_text())
    (folder/"measure.tcl").write_text(script+"\nwrite_sdf -no_timestamp -include_typ -digits 6 raw.sdf\n")
    names = info["launches"] + info["middles"] + info["captures"]
    timing = dict(uncertainty_ps=20, corners=[])
    cases, model = [], None
    for corner in screen.CORNERS:
        tag = corner[:2]
        lib = Path(os.environ["SKY130HD"]).resolve() / f"{screen.PREFIX}{corner}.lib"
        require(screen.digest(lib) == layout["sha256"][lib.name], "changed library")
        work = folder/tag
        work.mkdir()
        tagged, cells_v = mux.generate(lib, {kind for kind,_ in cells.values()})
        require(model is None or model == cells_v, "cell functions changed")
        model = cells_v
        (work/lib.name).write_text(tagged)
        screen.run(["sta","-threads","1","-no_init","-exit","../measure.tcl"],work,"sta.log",
                   TOP=info["top"], LIB=lib.name, NETLIST=str(net), PARASITICS=str(parasitics), INTERNAL="0")
        (work/lib.name).unlink()
        require("Warning:" not in (work/"sta.log").read_text() and
                not (work/"limits.rpt").read_text().strip(), "STA warning or electrical violation")
        screen.check_annotation(work/"parasitics.rpt")
        pins = screen.endpoints(work/"paths.tsv", {a+"/D" for a in names[n:]})
        timing["corners"].append(dict(name=corner, endpoints=pins))
        pulse = screen.check_pulses(work/"pulse.rpt", {a+"/CLK" for a in names}, 20)["min_period_ps"]
        setup = max(p["late_ps"] + p["setup_ps"] + 20 for p in pins)
        hold = min(p["early_ps"] - p["hold_ps"] - 20 for p in pins)
        require(hold >= 0, "negative hold slack")
        raw = (work/"raw.sdf").read_text()
        try:
            sdf, coverage = trial.delays(raw, cells, info["captures"], model)
        except ValueError as error:
            if tag != "ff" or not str(error).startswith("negative delay at connected"):
                raise
            info.setdefault("excluded",{})[tag] = dict(reason=str(error),
                raw_sha256=screen.digest(work/"raw.sdf"),setup_ps=setup,pulse_ps=pulse,
                hold_slack_ps=hold)
            continue
        path = folder/(tag+".sdf")
        path.write_text(sdf)
        info["annotation"][tag] = dict(coverage, sdf_sha256=screen.digest(path))
        margin = choose(setup, pulse, launch.requirements(raw,info["launches"]),
                        clock_insertions(sdf, names), info["captures"][0])
        period = margin["period_ps"]
        info["tradeoff"][tag] = dict(setup_ps=setup, pulse_ps=pulse, hold_slack_ps=hold,
                                     period_ps=period, capture_ps=k*period, input=margin)
        cases.append([tag, period, k])
    (folder/"cells.v").write_text(model)
    screen.dump(folder/"timing.json", timing)
    screen.dump(folder/"cases.json", cases)
    (folder/"gate_tb.sv").write_text(bench(label, info, timing, cells))
    info["sha256"] = {f:screen.digest(folder/f) for f in
                      ("vectors.hex","routed.v","timing.json","cells.v","gate_tb.sv","cases.json")}
    screen.dump(folder/"manifest.json", info)
    print(folder, cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial")
    parser.add_argument("label")
    args = parser.parse_args()
    prepare(args.trial, args.label)
