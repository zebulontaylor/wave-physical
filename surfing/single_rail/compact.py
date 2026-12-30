"""Map the compact unsigned dot product onto FAST relay banks.

From wave-physical with SKY130HD set, use a fresh output directory.

python3 -B -m surfing.single_rail.compact /tmp/compact --banks 3 --depth 5 \
    --first-spread-ps 790 --spread-ps 800
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from . import balance, map as mapper, screen

RTL = mapper.RTL.with_name("dot4compact.sv")


def source():
    """Expose the logic between the launch and capture registers."""
    text = RTL.read_text()
    boundary = """    logic [15:0] a_q, b_q;
    wire [9:0] d;
    always_ff @(posedge clk) begin
        a_q <= a;
        b_q <= b;
        sum <= d;
    end"""
    if text.count(boundary) != 1:
        raise ValueError("unexpected dot4compact register boundaries")
    text = text.replace(boundary, "    wire [9:0] d; assign sum=d;")
    return (text.replace("module dot4compact_wave (", "module dot (")
            .replace("    input  logic        clk,\n", "")
            .replace("a_q", "a").replace("b_q", "b"))


def synthesize(out, liberty):
    """Keep the shared XOR and inverting carries in the explicit HD adders."""
    header, *blocks = re.split(r'(?=^    cell \(")', liberty.read_text(), flags=re.M)
    selected = {block.split('"')[1].removeprefix(mapper.PREFIX): block for block in blocks}
    kinds = sorted(mapper.LOGIC | mapper.DELAYS)
    (out / "small.lib").write_text(header + "".join(selected[k] for k in kinds) + "\n}\n")
    (out / "source.v").write_text(source())
    mapper.yosys(out, "synth", """read_liberty -lib small.lib
read_verilog -DSKY130_COMPACT -sv source.v
synth -top dot -flatten -noabc
clean
write_json logic.json
""")
    return mapper.read_graph(out)


def prove_reference(out):
    """Connect the weighted partial products to the original dot4 RTL.

    The compact proof expands the adders into weighted products. Check the
    same four unsigned products against dot4 before comparing the emitted
    gates with the compact arithmetic.
    """
    if (out / "source.v").read_text() != source():
        raise ValueError("unexpected compact source")
    proof = RTL.parents[1] / "formal/compact.py"
    result = subprocess.run([sys.executable, "-B", str(proof)], capture_output=True,
                            text=True, check=True)
    (out / "weights.log").write_text(result.stdout)
    (out / "products.v").write_text("""module dot(input [15:0] a,b,output [9:0] sum);
wire [7:0] terms [0:3];
for (genvar i = 0; i < 4; i++)
    assign terms[i] = a[4*i +: 4] * b[4*i +: 4];
wire [8:0] lo = terms[0] + terms[1];
wire [8:0] hi = terms[2] + terms[3];
assign sum = lo + hi;
endmodule
""")
    (out / "original.v").write_text(mapper.SOURCE)
    mapper.yosys(out, "reference", f"""read_verilog -sv "{mapper.RTL}" original.v
synth -top dot -flatten -noabc
write_blif original.blif
design -reset
read_verilog -sv products.v
synth -top dot -flatten -noabc
write_blif products.blif
""")
    mapper.cec(out, "original.blif", "products.blif", "products.log")


def compile_dot(out, liberty, banks=3, depth=None):
    out.mkdir(parents=True, exist_ok=False)
    design = mapper.assemble(*synthesize(out, liberty), banks, depth, pulse=True)
    mapper.emit(out, design)
    mapper.prove(out, design)
    design["sha256"] = {p.name: sha256(p.read_bytes()).hexdigest()
                        for p in (mapper.RTL, liberty, out / "mapped.v")}
    (out / "design.json").write_text(json.dumps(design, indent=2) + "\n")
    return design


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    parser.add_argument("--banks", type=int, default=3)
    parser.add_argument("--depth", type=int)
    parser.add_argument("--first-spread-ps", type=int)
    parser.add_argument("--spread-ps", type=int)
    parser.add_argument("--allowance-ps", type=int, default=100)
    args = parser.parse_args()
    base = args.out / "base"
    compile_dot(base, args.liberty, args.banks, args.depth)
    area = screen.relay_area(screen.LEF)
    print(screen.measure(base, args.liberty, area))
    if args.spread_ps is not None or args.first_spread_ps is not None:
        out = args.out / "balanced"
        balance.balance(base, out, args.liberty, args.spread_ps, args.allowance_ps,
                        first_spread=args.first_spread_ps, time_limit=1)
        print(screen.measure(out, args.liberty, area))


if __name__ == "__main__":
    main()
