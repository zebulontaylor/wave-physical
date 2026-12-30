"""Factor each Forney power into quadratic maps and sweep the register boundary."""

import json
import os
from pathlib import Path
import sys

from map import BUILD, ROOT, HERE, screen, timing, classify

sys.path.insert(0, str(ROOT.parent/"wave-array/surfing/fec"))
from reference.rs544 import mul


def power(x, exponent):
    y = 1
    for _ in range(exponent):
        y = mul(y, x)
    return y


def quadratic(exponent):
    """Recover each coefficient using basis values and pairwise differences."""
    if exponent not in (3, 5):
        raise ValueError("expected a quadratic power")
    columns = {}
    for a in range(10):
        columns[a,a] = power(1<<a, exponent)
        for b in range(a):
            columns[a,b] = power((1<<a) | (1<<b), exponent) ^ columns[a,a] ^ columns[b,b]
    return [[(a,b) for (a,b),v in columns.items() if v >> i & 1] for i in range(10)]


def parity(terms):
    if len(terms) == 1:
        return terms[0]
    k = len(terms)//2
    return f"({parity(terms[:k])} ^ {parity(terms[k:])})"


def source(exponent, group):
    # Power fifteen is the fifth power of the cube. The narrow cut stores only the cube.
    cuts = group != 0
    stages = [3] if exponent == 3 else [3,5]
    top = f"fec_pow{exponent}_" + ("pipe" if cuts else "wave")
    lines = [f"module {top}(input wire clk, input wire [9:0] data, output reg [9:0] result);",
             "    reg [9:0] data_q;", "    always @(posedge clk) data_q <= data;"]
    src = "data_q"
    for step, stage in enumerate(stages):
        body, m = [], []
        dst = f"q{step}"
        label = f"mid{step}"
        for i,row in enumerate(quadratic(stage)):
            terms = [f"{src}[{a}]" if a == b else f"({src}[{a}] & {src}[{b}])" for a,b in row]
            if group > 1:
                chunks = [terms[k:k+group] for k in range(0,len(terms),group)]
                terms = [f"{label}[{len(m)+j}]" for j in range(len(chunks))]
                m.extend(map(parity,chunks))
            body.append(f"    assign {dst}[{i}] = {parity(terms)};")
        if m:
            lines.append(f"    reg [{len(m)-1}:0] {label};")
            lines.extend(f"    always @(posedge clk) {label}[{i}] <= {s};" for i,s in enumerate(m))
        lines.append(f"    wire [9:0] {dst};")
        lines.extend(body)
        src = dst
        if cuts and step != len(stages)-1:
            lines += ["    reg [9:0] cube;", f"    always @(posedge clk) cube <= {dst};"]
            src = "cube"
    return top, "\n".join(lines + [f"    always @(posedge clk) result <= {src};","endmodule",""])


def screen_one(exponent, group, tt):
    top, text = source(exponent, group)
    folder = BUILD / f"pow{exponent}_g{group}"
    folder.mkdir(parents=True,exist_ok=True)
    rtl = folder/"core.sv"
    rtl.write_text(text)
    screen.synthesize(folder,top,rtl,tt)
    module = json.loads((folder/"mapped.json").read_text())["modules"][top]
    stats, = json.loads((folder/"stats.json").read_text())["modules"].values()
    regs = {n:c["connections"] for n,c in module["cells"].items() if "CLK" in c["connections"]}
    rows = timing(folder, top, tt, regs, [], classify(module,regs))
    return dict(top=top, middles=len(regs)-20, area_um2=stats["area"],
                periods_ps={k:max(v["setup_ps"],v["pulse_ps"]) for k,v in rows.items()},
                electrical=all(not v["violations"] for v in rows.values()),
                rtl_sha256=screen.digest(rtl))


if __name__ == "__main__":
    tt = Path(os.environ["SKY130HD"]).resolve() / (screen.PREFIX + screen.CORNERS[0] + ".lib")
    rows = {}
    for exponent,groups in [(3,[0,2,3,4,5,6,8,12]), (15,[0,1,3,4,6])]:
        for group in groups:
            key = f"pow{exponent}_g{group}"
            rows[key] = screen_one(exponent,group,tt)
            print(key,rows[key],flush=True)
    screen.dump(HERE/"products.json",rows)
