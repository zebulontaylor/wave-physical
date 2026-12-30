"""SKY130 HD clock source and its two receiver loads. All stimulus times are in ps."""

import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build/clock/oscillator"
sys.path.insert(0, str(ROOT))
from surfing.reference import hd
from surfing.tile import run
from surfing.tile.trace import edges, read_raw

ARCHIVE = ROOT.parent / "wave-lab/reports/calibration/tile_cm3100"
OBSERVED = ARCHIVE / "ocv/measured.json"
CODES = {tag: row["calibration"]["clk_code"]
         for tag, row in json.loads(OBSERVED.read_text())["cases"].items()}
CASES = ("nominal", "restart", "drop", "raise", "minus", "plus", "gds", "short", "adjusted")
TAPS = (10, 12, 16)
SHORT = (2, 4, 10)
ADJUSTED = (14, 16, 18)
GDS = ROOT / "pvt/cellrc"
STEPS = {"ff": 10, "tt": 15, "ss": 55}
SCHEDULE_PS = {"ff": 2000, "tt": 3200, "ss": 12500}
VECTORS = ("enable", "gate", "raw", "gated", "write", "q0", "q1", "sel1", "sel2", "sel3")


def source(taps=TAPS, delays=2):
    """Return the same source and gate for all three process models."""
    early, middle, late = taps
    if not 0 < early < middle < late or any(n % 2 for n in taps):
        raise ValueError("need increasing even taps")
    lines = []

    def cell(name, kind, inputs, out):
        lines.append(f"X{name} {inputs} 0 0 vdd vdd {out} {kind}")
        if out not in ("raw", "gated"):
            lines.append(f"C{out} {out} 0 1f")

    def latch(d, open_when, q):
        # Set and reset are active low. Both return high while holding.
        cell(q+"s", "nand2_1", f"{d} {open_when}", q+"s")
        cell(q+"r", "nand2_1", f"{q}s {open_when}", q+"r")
        cell(q, "nand2_1", f"{q}s {q}b", q)
        cell(q+"b", "nand2_1", f"{q}r {q}", q+"b")

    latch("bit0", "write", "q0")
    latch("bit1", "write", "q1")
    cell("code1", "and2_1", "q0 q1b", "sel1")
    cell("code2", "and2_1", "q0b q1", "sel2")
    cell("code3", "and2_1", "q0 q1", "sel3")

    # When parked the NAND holds ring high and raw low. The enable latch
    # opens on this phase. A stop during a high raw pulse waits for its end.
    latch("enable", "ring", "en")
    cell("start", "nand2_1", "feedback en", "ring")
    if delays == 1:
        cell("delay1", "dlygate4sd3_1", "ring", "n0")
    elif delays == 2:
        cell("delay1", "dlygate4sd3_1", "ring", "mid")
        cell("delay2", "dlygate4sd3_1", "mid", "n0")
    else:
        raise ValueError("expected one or two delay cells")
    for i in range(1, late+1):
        cell(f"inv{i}", "clkinv_2", f"n{i-1}", f"n{i}")
    cell("early", "a22oi_1", f"n{early} sel1 n{middle} sel2", "early")
    cell("late", "nand2_1", f"n{late} sel3", "late")
    cell("tap", "nand2_1", "early late", "feedback")

    cell("raw", "clkinv_2", "ring", "raw")
    cell("phase", "clkinv_2", "raw", "low")
    latch("gate", "low", "pass")
    cell("mask", "nand2_1", "raw pass", "masked")
    cell("gated", "clkinv_4", "masked", "gated")
    return lines


def load():
    return ["Cbridge raw 0 3.3314f", "Xbridge raw 0 0 vdd vdd bx clkbuf_4", "Cbx bx 0 9.64655f",
            "Ctile gated 0 35.7554f", "Xantenna gated 0 0 vdd vdd diode_2",
            "Xtile gated 0 0 vdd vdd tx clkbuf_4", "Ctx tx 0 93.65f"]


def stimulus(codes, period, cycles, vdd):
    """Use one parked write per start. The data pins return to zero before enable."""
    def pwl(node, initial, changes):
        text = f"V{node} {node} 0 PWL(0 {initial*vdd}"
        for stamp in changes:
            text += f" {stamp-25}p {initial*vdd} {stamp+25}p {(1-initial)*vdd}"
            initial = 1-initial
        return text+")"

    toggles = {n: [] for n in ("bit0", "bit1", "write", "enable", "gate")}
    stop = 0
    for code in codes:
        if stop:
            toggles["write"].append(stop+1000)
        for i in (0, 1):
            if code & (1 << i):
                toggles[f"bit{i}"] += [stop+2000, stop+8500]
        toggles["write"].append(stop+6000)
        start = stop+10000
        first = start+4*period
        last = first+cycles*period
        toggles["gate"] += [first, last]
        toggles["enable"] += [start, last+2*period]
        stop = last+4*period
    return [pwl(n, int(n == "write"), t) for n, t in toggles.items()], stop


def experiment(corner, case):
    if case not in CASES:
        raise ValueError(case)
    selected = CODES[corner]
    codes = [selected]
    cycles = 72 if case in ("nominal", "adjusted") else 5
    if case == "restart":
        codes = [*sorted({1, 2, 3}-{selected}), 0, selected]
    delta = {"drop": -2, "raise": 2}.get(case, 0)
    shift = {"minus": -25, "plus": 25}.get(case, 0)
    vdd, temp = run.CORNERS[corner][:2]
    return dict(corner=corner, case=case, codes=codes, cycles=cycles,
                supply_v=round(vdd*(1+delta/100), 5), temperature_c=temp, shift_mv=shift,
                step_ps=STEPS[corner], schedule_ps=SCHEDULE_PS[corner])


def extracted(path, pins):
    """Replace the source cells and both clock receivers with GDS-based netlists."""
    content = path.read_text()
    parts = [(GDS/name).read_text() for name in ("oscillator.spice", "monitor.spice")]
    for kind in sorted({row.split()[-1] for row in source()+load() if row.startswith("X")} - {"diode_2"}):
        pattern = rf"^\.subckt {kind} .*?^\.ends$"
        subckt, = re.findall(pattern, "\n".join(parts), re.M | re.S)
        if subckt.splitlines()[0].split()[2:] != pins[kind]:
            raise ValueError(f"GDS and SPICE disagree on {kind} pins")
        content, count = re.subn(pattern, subckt, content, flags=re.M | re.S)
        if count != 1:
            raise ValueError(f"expected one schematic for {kind}")
    path.write_text(content)


def deck(dest, spec):
    pins = hd.stage(dest, spec["corner"])
    cells = source(SHORT if spec["case"] == "short" else TAPS)
    if spec["case"] == "adjusted":
        cells = source(ADJUSTED, 1)
    if spec["case"] in ("gds", "short", "adjusted"):
        extracted(dest/"hd.spice", pins)
    for line in cells+load():
        if line.startswith("X") and len(line.split())-2 != len(pins[line.split()[-1]]):
            raise ValueError(line)
    vdd = spec["supply_v"]
    controls, stop = stimulus(spec["codes"], spec["schedule_ps"], spec["cycles"], vdd)
    if spec["case"] != "nominal":
        # Keep the final integration point distinct from a rounded fixed step.
        stop += 3
    step = spec["step_ps"]
    commands = []
    if spec["shift_mv"]:
        models = (dest/"hd.spice").read_text()
        for line in cells:
            inst, *_, kind = line.split()
            if not inst.startswith(("Xinv", "Xdelay")):
                continue
            block, = re.findall(rf"^\.subckt {kind} .*?^\.ends$", models, re.M | re.S)
            for dev in re.findall(r"^(M\d+) .*sky130_fd_pr__nfet_01v8__model ", block, re.M):
                param = f"@m.{inst.lower()}.{dev.lower()}[delvto]"
                commands += [f"alter {param} = {spec['shift_mv']/1000}", f"print {param}"]
        if len(commands) != 2*40:
            raise ValueError("expected 40 delay-line NFETs")
    body = [f"HD clock source {spec['corner']}", ".option scale=1u klu",
            f".temp {spec['temperature_c']}",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            ".include models.spice", ".include hd.spice", f"Vdd vdd 0 {vdd}",
            *cells, *load(), *controls,
            ".save " + " ".join(f"v({n})" for n in VECTORS),
            ".control", "set num_threads=1", *commands,
            f"tran {step}p {stop}p 0 {step}p", "write trace.raw all",
            "rusage all", "quit", ".endc", ".end", ""]
    return "\n".join(body), stop


def simulate(tag, case):
    dest = BUILD / f"{tag}_{case}"
    spec = experiment(tag, case)
    print("Starting", dest, flush=True)
    text, stop = deck(dest, spec)
    (dest/"run.sp").write_text(text)
    run.simulate(dest)
    t, traces = read_raw(dest/"trace.raw", stop)
    print(tag, case, len(t), "samples", flush=True)
    rise = edges(t, traces["gated"], spec["supply_v"]/2)["rise_ps"]
    print(f"{len(rise)} gated rises", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=CASES)
    parser.add_argument("tag", nargs="+", choices=CODES)
    args = parser.parse_args()
    for corner in args.tag:
        simulate(corner, args.case)
