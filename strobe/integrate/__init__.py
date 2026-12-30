"""Route a balanced trial with its programmable clock network."""

import os
from pathlib import Path
import re
import shutil
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT.parent / "wave-eda")]
import screen
from trial import read, verify_hashes
from equiv.check import check


def connect(design, top, strobe, captures):
    """Copy the mapped strobe, changing only the clock connections on the datapath."""
    module = design["modules"][top]
    cells, nets, ports = module["cells"], module["netnames"], module["ports"]
    if "code" in nets or any(n.startswith("wp_strobe_") for n in cells | nets):
        raise ValueError("code and wp_strobe_* are reserved by the strobe")
    highest = max(b for n in nets.values() for b in n["bits"] if isinstance(b, int))
    clk, = ports["clk"]["bits"]
    original = strobe["ports"]
    wires = {original["clk"]["bits"][0]: clk}
    for name, net in strobe["netnames"].items():
        if name == "clk":
            continue
        bits = [wires.setdefault(b, highest + 1 + len(wires)) for b in net["bits"]]
        if name == "code":
            ports[name] = dict(direction="input", bits=bits)
        else:
            name = "wp_strobe_" + name
        nets[name] = dict(net, bits=bits)
    for name, cell in cells.items():
        if "CLK" in cell["connections"]:
            bank = "capture" if name + "/D" in captures else "launch"
            cell["connections"]["CLK"] = nets["wp_strobe_" + bank + "_clk"]["bits"]
    for name, cell in strobe["cells"].items():
        pins = {pin: [wires[b] for b in bits] for pin, bits in cell["connections"].items()}
        pin_dirs = {pin: spec["direction"] for pin, spec in design["modules"][cell["type"]]["ports"].items()}
        cells["wp_strobe_" + name] = dict(cell, connections=pins, port_directions=pin_dirs)


def route(trial, out):
    manifest, = (trial / "route").glob("*_wave/trial.json")
    spec = read(manifest)
    top = spec["top"]
    source = trial / top
    folder = out / top
    routed = out / "route" / top
    pdk = Path(os.environ["SKY130HD"]).resolve()
    libs = {c: pdk / (screen.PREFIX + c + ".lib") for c in screen.CORNERS}
    verify_hashes([source / "mapped.json", source / "mapped.v", manifest.parent / "timing.json",
                   manifest.parent / "routed.v", *libs.values()], spec["sha256"])
    if spec.get("launch_clock_stages") or spec.get("capture_clock_stages"):
        raise ValueError("expected a datapath trial without clock offsets")
    inventory = screen.inventory(source, top, tuple(spec["bits"]))
    verify_hashes([HERE.parent / "wave_strobe.v", *libs.values()],
                  read(HERE.parent / "results.json")["sha256"])
    out.mkdir(parents=True)
    folder.mkdir()
    shutil.copyfile(HERE.parent / "wave_strobe.v", folder / "wave_strobe.v")
    screen.run(["yosys", "-p", "read_verilog wave_strobe.v; write_json strobe.json"],
               folder, "strobe.log")
    design = read(source / "mapped.json")
    connect(design, top, read(folder / "strobe.json")["modules"]["wave_strobe"], inventory[0])
    screen.dump(folder / "mapped.json", design)
    screen.run(["yosys", "-p", f"read_json mapped.json; hierarchy -check -top {top}; "
                "check -assert; write_verilog -noattr -noexpr mapped.v"], folder, "yosys.log")
    # CTS must stop at the two drivers. A root at clk inserts trees on
    # individual delay taps and compensates the intentional offset.
    routed.mkdir(parents=True)
    script = (ROOT / "route/route.tcl").read_text()
    before, after = script.split("set cts_args {}")
    args = "-no_insertion_delay -clk_nets {wp_strobe_launch_clk wp_strobe_capture_clk}"
    (routed / "route.tcl").write_text(before + "set cts_args {" + args + "}" + after)
    screen.run(["flock", "/tmp/wavepipe-physical.lock", "flock", str(ROOT / "build/route.lock"),
                os.getenv("OPENROAD", "openroad"), "-no_init", "-exit", "-threads", "4", "route.tcl"],
               routed, "openroad.log", SKY130HD=str(pdk), WAVE_CORE_UM=str(spec["core_um"]),
               WAVE_CLOCK_PORT="clk", WAVE_SEED_ODB="", WAVE_REFIT_CAPTURE="0", WAVE_LAUNCH_STAGES="0",
               WAVE_CAPTURE_STAGES="0")
    log = (routed / "openroad.log").read_text()
    if f"ROUTE top={top} routed=1 drc=0 antenna=0" not in log:
        raise ValueError("missing clean routing result")
    area, = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.MULTILINE)
    proof = check(top, folder / "mapped.v", routed / "routed.v", libs[screen.CORNERS[0]], routed=True)
    screen.dump(routed / "equivalence.json", proof)
    return spec, inventory, libs, routed, float(area)
