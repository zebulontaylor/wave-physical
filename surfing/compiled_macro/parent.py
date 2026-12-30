"""Map the retimed scalar CPU around one registered macro."""

from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys

from surfing.wires.report import digest

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parents[2]
RV = WORKSPACE / "wave-rv32"
OP = RV / "surfing/exec"
CORE = RV / "rtl/rv32_surf_retimed.sv"
TOP = "rv32_surf_retimed"
HD = "sky130_fd_sc_hd__"


def prove_operation(graph):
    """Prove both settled rails against the CPU's registered arithmetic specification."""
    sys.path.append(str(WORKSPACE / "wave-eda"))
    from surfing.lower import Region
    from surfing.lower.prove import prove, validate

    region = Region.read(OP / "operation.json", [OP / "operation.sv"])
    validate(graph, region)
    expected = [f"{bank}[{i}]" for bank in ("a", "b") for i in range(32)] + ["sub"]
    if graph["launch"] != expected or graph["capture"] != [f"result[{i}]" for i in range(32)]:
        raise ValueError("wrong CPU arithmetic port order")
    prove(graph, region.manifest, region.module, region.sources)


def verify_mapping(design, macro, latency):
    cells = design["cells"]
    [(instance, block)] = [(n, c) for n, c in cells.items() if c["type"] == macro]
    if any(c["type"] != macro and not c["type"].startswith(HD) for c in cells.values()):
        raise ValueError("unmapped logic in parent")
    pins = block["connections"]
    nets = design["netnames"]
    uses = Counter(bit for cell in cells.values() for bits in cell["connections"].values()
                   for bit in bits)
    expected = dict(clk=design["ports"]["clk"]["bits"], clear=design["ports"]["macro_clear"]["bits"])
    for key, port, pin, kind, count in (("drive", "ext", "X", "buf_12", 65),
                                         ("isolate", "out", "A", "buf_2", 32)):
        for i in range(count):
            buf = cells[f"arithmetic.{key}[{i}].driver"]
            if buf["type"] != HD + kind:
                raise ValueError(f"wrong buffer on {port}{i}")
            tx, q = buf["connections"]["A"], buf["connections"]["X"]
            if key == "drive" and tx != [nets["arithmetic.word"]["bits"][i]]:
                raise ValueError("launch buffer does not take the issue word")
            if key == "isolate" and (tx != [nets["arithmetic.captured"]["bits"][i]]
                                     or q != [design["ports"]["dmem_addr"]["bits"][i]]):
                raise ValueError("isolation buffer does not drive the address directly")
            if uses[buf["connections"][pin][0]] != 2:
                raise ValueError(f"unexpected driver or load on {port}{i}")
            expected[f"{port}{i}"] = buf["connections"][pin]
    if pins != expected or len({bits[0] for bits in pins.values()}) != len(pins):
        raise ValueError("missing, aliased or misordered macro pin")
    flops = [c for c in cells.values() if c["type"].startswith(HD + "df")]
    pending = nets["arithmetic.pending"]["bits"]
    if (len(set(pending)) != latency + 1 or nets["arithmetic.valid"]["bits"] != pending[-1:]
            or not set(pending) <= {c["connections"]["Q"][0] for c in flops}):
        raise ValueError("missing validity pipeline")
    return dict(top=TOP, instance=instance, controller_flops=len(flops), validity_flops=len(pending),
                latency=latency, signal_pins=len(pins))


def map_parent(out, macro, lib, latency):
    if latency < 1:
        raise ValueError("capture index must be positive")
    (out / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 0\n")
    (out / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_verilog -sv macro.v adapter.v "{HERE / 'rv32_bind.sv'}" "{CORE}"
chparam -set LATENCY {latency} {TOP}
hierarchy -check -top {TOP}
proc
flatten -noscopeinfo
rename -top {TOP}
cd {TOP}
expose -input w:arithmetic.macro_clear
rename arithmetic.macro_clear macro_clear
rename arithmetic.region.block u_exec
cd ..
synth -top {TOP} -flatten -noabc
dfflibmap -dont_use sky130_fd_sc_hd__edf* -liberty "{lib}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{lib}" -constr abc.constr
clean -purge
rename -enumerate
check -assert
select -assert-count 1 t:{macro}
write_verilog -noattr -noexpr mapped.v
tee -o stats.json stat -json -liberty "{lib}"
write_json mapped.json
""")
    with (out / "yosys.log").open("w") as log:
        subprocess.run(["yosys", "-s", "map.ys"], cwd=out, stdout=log,
                       stderr=subprocess.STDOUT, check=True)
    design = json.loads((out / "mapped.json").read_text())["modules"][TOP]
    result = verify_mapping(design, macro, latency)
    stats = json.loads((out / "stats.json").read_text())["design"]
    # This is the only receiver beyond each output port before parent routing.
    cell = lib.read_text().split('cell ("sky130_fd_sc_hd__buf_2") {', 1)[1].split('    cell (', 1)[0]
    pin = cell.split('pin ("A") {', 1)[1].split("}", 1)[0]
    isolation_ff = round(1000 * float(re.search(r"\bcapacitance : ([\d.]+)", pin)[1]), 6)
    return dict(result, controller_cell_area_um2=stats["area"], output_sink_tt_ff=isolation_ff,
                yosys=subprocess.check_output(
        ["yosys", "-V"], text=True).strip(), sha256={p.name: digest(p) for p in
        (lib, CORE, HERE / "rv32_bind.sv", OP / "operation.json", OP / "operation.sv", out / "mapped.v")})
