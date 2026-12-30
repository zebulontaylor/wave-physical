"""Prove a mapped dot product or four-dot tile against the original SystemVerilog."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .check import inventory

RTL = Path(__file__).resolve().parents[2] / "wave-array" / "rtl"
SOURCES = {
    "dot4compact_wave": ("dot4compact.sv",),
    "dot4csa_wave": ("dot4csa.sv",),
    "tiledcompact_wave": ("dot4compact.sv", "tiledcompact.sv"),
    "tiledcompact_pipe": ("dot4compact.sv", "tiledcompact.sv"),
    "tiledcsa_wave": ("dot4csa.sv", "tiledcsa.sv"),
}

# A pipeline cut adds one cycle. Delay only the reference used by the proof.
ALIGN = """
read_verilog -sv <<SV
module tiledcompact_pipe(
    input logic clk, input logic [31:0] rows, cols, output logic [39:0] sums
);
    wire [39:0] next_sums;
    tiledcompact_wave tile(.clk, .rows, .cols, .sums(next_sums));
    always_ff @(posedge clk) sums <= next_sums;
endmodule
SV
"""

# After filling the register banks from arbitrary initial state, both designs
# must emit the same transaction for every possible first pair of operands.
# ABC simplifies the common logic before SAT compares all output bits.
PROOF = """
read_verilog -sv {sources}
{align}
synth -top {top} -flatten -noabc
rename -top reference
design -stash reference
read_liberty -ignore_miss_func cells.lib
read_verilog -noautowire mapped.v
hierarchy -check -top {top}
check -assert
write_json mapped.json
flatten -noscopeinfo
check -assert
select -assert-count {registers} t:$_DFF_P_
select -assert-none t:$_DLATCH* t:$_DFF_N* t:$_DFFSR* t:$tribuf
rename -top gate
design -copy-from reference reference
miter -equiv -flatten -make_outputs reference gate comparison
hierarchy -top comparison
opt
abc -g AND
opt
check -assert
sat -seq {steps} -prove-skip {edges} -verify -prove trigger 0 -show-ports
"""


def prove_tile(folder, tt, top="tiledcsa_wave", *, midpoint_bits=0):
    """Check folder/mapped.v with the same TT Liberty as the mapper."""
    if top not in SOURCES:
        raise ValueError(f"no arithmetic RTL reference for {top}")
    pipeline = top == "tiledcompact_pipe"
    if type(midpoint_bits) is not int or midpoint_bits < 0 or bool(midpoint_bits) != pipeline:
        raise ValueError("a positive midpoint width is required only for tiledcompact_pipe")
    if top.startswith("tiled"):
        widths = dict(clk=1, rows=32, cols=32, sums=40)
        output = "sums"
    else:
        widths = dict(clk=1, a=16, b=16, sum=10)
        output = "sum"
    registers = sum(widths.values()) - 1 + midpoint_bits
    edges = 3 if pipeline else 2
    with TemporaryDirectory() as scratch:
        work = Path(scratch)

        def stage(path, name):
            data = path.read_bytes()
            (work / name).write_bytes(data)
            return sha256(data).hexdigest()

        rtl = {f: stage(RTL / f, f) for f in SOURCES[top]}
        mapped = stage(folder / "mapped.v", "mapped.v")
        cells = stage(tt, "cells.lib")
        script = PROOF.format(sources=" ".join(rtl), top=top, registers=registers,
                              align=ALIGN if pipeline else "", edges=edges, steps=edges+1)
        (work / "tile.ys").write_text(script)
        result = subprocess.run(["yosys", "-e", ".*", "tile.ys"], cwd=work, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if result.returncode:
            tail = "\n".join(result.stdout.splitlines()[-20:])
            raise ValueError(f"{top} RTL proof failed\n{tail}")
        design = json.loads((work / "mapped.json").read_text())

    # SAT steps assume a common active edge. Check clock wiring separately.
    ports, flops = inventory(design["modules"], top)
    tile = design["modules"][top]
    clk = tile["ports"]["clk"]["bits"]
    if len(flops) != registers or any(tile["cells"][n]["connections"]["CLK"] != clk for n in flops):
        raise ValueError(f"{top} requires {registers} registers driven directly by clk")
    expected = {p: ("output" if p == output else "input", width, 0, 0) for p, width in widths.items()}
    if ports != expected:
        raise ValueError(f"{top} has unexpected port layout")
    return dict(top=top, equivalent=True, yosys=design["creator"], mapped_sha256=mapped,
                proof_sha256=sha256(script.encode()).hexdigest(), capture_edge=edges,
                cells_sha256=cells, rtl_sha256=rtl, registers=len(flops), output_bits=widths[output])
