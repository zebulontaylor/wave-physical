"""Replace the final carry-save delay chains with selective storage."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from trial import CORNERS, PREFIX, balance, dump, read, run, screen, synthesize

SOURCE = ROOT.parent / "wave-array/rtl/dot4csa.sv"
PLANS = ROOT.parent / "wave-lab/reports/arithmetic/plans"
BASE = "dot4csa_wave"
MODES = ("low", "low3", "latch", "fall", "latchpad", "fallpad",
         "latchlean", "latchleanpad", "latchleanfix")


def plan_file(mode):
    return PLANS / ("csa2.json" if "lean" in mode else "csa5.json")


def settings(mode, name):
    if not name.startswith("csax_") or not name.replace("_", "").isalnum():
        raise ValueError("use a csax_ trial name with only letters, digits and underscores")
    libs = {c: Path(os.environ["SKY130HD"]).resolve() / f"{PREFIX}{c}.lib" for c in CORNERS}
    top = {"low": "dot4csa_pipe", "low3": "dot4csa_low3_pipe"}.get(mode, BASE)
    return ROOT / "build/trials" / name, top, libs


def replace(design, mode, top):
    modules = design["modules"]
    mod = modules[top] = modules.pop(BASE)
    cells, wires = mod["cells"], mod["netnames"]
    bit = max(b for wire in wires.values() for b in wire["bits"] if isinstance(b, int))

    def insert(name, kind, output, inputs):
        nonlocal bit
        bit += 1
        wires[name + "_net"] = dict(bits=[bit], hide_name=0, attributes={})
        cells[name] = dict(hide_name=0, type=PREFIX + kind, parameters={}, attributes={},
                           connections={**inputs, output: [bit]},
                           port_directions={**dict.fromkeys(inputs, "input"), output: "output"})
        return [bit]

    clk = mod["ports"]["clk"]["bits"]
    if mode.startswith("fall"):
        high = insert("tie_reset", "conb_1", "HI", {})
    # The padded variants add one stage on each of bits 4, 5 and 6.
    taps = {4: "wp_delay_20_0"}
    if mode.endswith("pad"):
        taps = {4: "wp_delay_20_1", 5: "wp_delay_10_0", 6: "wp_delay_9_0"}
    if "lean" in mode:
        taps = {i: f"wp_delay_{6+i}_0" for i in range(4, 10)}
        if mode in ("latchleanpad", "latchleanfix"):
            for i in range(4, 7):
                taps[i] = f"wp_delay_{6+i}_1"
                # Bit 4 can afford the original long delay to protect latch closure.
                if mode == "latchleanpad" or i != 4:
                    cells[taps[i]]["type"] = PREFIX + "clkdlybuf4s25_1"
    drivers = {c["connections"]["X"][0]: n for n, c in cells.items() if n.startswith("wp_delay_")}
    for i in range({"low3": 3, "low": 4}.get(mode, 10)):
        pins = cells[f"_{502+i}_"]["connections"]
        if pins["Q"] != [mod["ports"]["sum"]["bits"][i]]:
            raise ValueError("unexpected output order")
        data = pins["D"]
        while data[0] in drivers:
            stage = drivers[data[0]]
            if stage == taps.get(i):
                break
            data = cells.pop(stage)["connections"]["A"]
            del wires[stage + "_x"]
        if i < 4:
            kind, clock = "dfxtp_1", {"CLK": clk}
        elif mode.startswith("latch"):
            kind, clock = "dlxtp_1", {"GATE": clk}
        else:
            kind, clock = "dfrtn_1", {"CLK_N": clk, "RESET_B": high}
        pins["D"] = insert(f"store_{i}", kind, "Q", {"D": data, **clock})
    expected = {"low3": 148, "low": 136, "latchlean": 12, "latchleanpad": 15,
                "latchleanfix": 15}.get(mode, 97 if mode.endswith("pad") else 94)
    if sum(n.startswith("wp_delay_") for n in cells) != expected:
        raise ValueError("unexpected carry-save delay inventory")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES)
    parser.add_argument("name")
    args = parser.parse_args()
    build, top, libs = settings(args.mode, args.name)
    folder = build / top
    folder.mkdir(parents=True, exist_ok=False)
    tt = libs[CORNERS[0]]
    synthesize(folder, BASE, SOURCE, tt)
    balance(folder, BASE, plan_file(args.mode), tt)
    design = read(folder / "mapped.json")
    replace(design, args.mode, top)
    dump(folder / "mapped.json", design)
    edit = folder / "edit.ys"
    edit.write_text(edit.read_text().replace(BASE, top))
    run(["yosys", "edit.ys"], folder, "edit.log")
    subprocess.run(["flock", "/tmp/wavepipe-csa-explore.lock", ROOT / "route/run.sh",
                    "--top", top], check=True, env={**os.environ, "WAVE_BUILD_DIR": str(build),
                    "WAVE_CORE_UM": "130", "WAVE_CLOCK_PORT": "clk", "WAVE_LAUNCH_STAGES": "0",
                    "WAVE_CAPTURE_STAGES": "0", "WAVE_REFIT_CAPTURE": "0"})
    if args.mode.startswith("low"):
        screen(argparse.Namespace(routed=True, uncertainty_ps=20, guard_ps=20),
               top[:-5], "pipe", libs, build=build, source=SOURCE,
               expected_counts=(32, 10, 3 if args.mode == "low3" else 4), remap=False)


if __name__ == "__main__":
    main()
