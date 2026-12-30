"""Screen an extra cut after the cube monomials, before the parity trees."""

import json
import os
from pathlib import Path
from products import quadratic, parity
from drive import plan
from map import BUILD, HERE, screen, timing, classify

TOP = "fec_pow3_pipe"


def source(groups):
    lines = [f"module {TOP}(input wire clk, input wire [9:0] data, output reg [9:0] result);",
             "    reg [9:0] data_q;", "    always @(posedge clk) data_q <= data;"]
    rows = quadratic(3)
    pairs = sorted({p for row in rows for p in row})
    lines.append(f"    reg [{len(pairs)-1}:0] terms;")
    for i,(a,b) in enumerate(pairs):
        expr = f"data_q[{a}]" if a == b else f"data_q[{a}] & data_q[{b}]"
        lines.append(f"    always @(posedge clk) terms[{i}] <= {expr};")
    bits = [[f"terms[{pairs.index(p)}]" for p in row] for row in rows]
    for stage,group in enumerate(groups):
        mids = []
        for i,row in enumerate(bits):
            chunks = [row[j:j+group] for j in range(0,len(row),group)]
            bits[i] = [f"mid{stage}[{len(mids)+j}]" for j in range(len(chunks))]
            mids.extend(map(parity,chunks))
        lines.append(f"    reg [{len(mids)-1}:0] mid{stage};")
        for j,expr in enumerate(mids):
            lines.append(f"    always @(posedge clk) mid{stage}[{j}] <= {expr};")
    for i,row in enumerate(bits):
        lines.append(f"    always @(posedge clk) result[{i}] <= {parity(row)};")
    return "\n".join(lines+["endmodule",""])


def screen_one(groups,tt):
    folder = BUILD/("cube_"+"".join(map(str,groups)))
    folder.mkdir(parents=True,exist_ok=True)
    rtl = folder/"core.sv"
    rtl.write_text(source(groups))
    screen.synthesize(folder,TOP,rtl,tt)
    if groups == [2,3]:
        screen.dump(HERE/"drive4.json",plan(folder))
    script = (folder/"map.ys").read_text()
    edit = "chtype -set sky130_fd_sc_hd__dfxtp_4 w:data %x1 t:sky130_fd_sc_hd__dfxtp_1 %i"
    (folder/"drive.ys").write_text(script.replace("rename -enumerate",edit+"\nrename -enumerate"))
    screen.run(["yosys","drive.ys"],folder,"drive.log")
    module = json.loads((folder/"mapped.json").read_text())["modules"][TOP]
    stats, = json.loads((folder/"stats.json").read_text())["modules"].values()
    regs = {n:c["connections"] for n,c in module["cells"].items() if "CLK" in c["connections"]}
    # Directly bypassed data_q bits can also feed the next register. Check each resized pin.
    inputs = set(module["ports"]["data"]["bits"])
    upgraded = {n for n,c in module["cells"].items() if c["type"].endswith("dfxtp_4")}
    if {regs[n]["D"][0] for n in upgraded} != inputs or len(upgraded) != 10:
        raise ValueError("wrong resized bank")
    rows = timing(folder,TOP,tt,regs,[],classify(module,regs))
    return dict(groups=groups,depth=2+len(groups),flops=len(regs),area_um2=stats["area"],
                rtl_sha256=screen.digest(rtl),mapped_sha256=screen.digest(folder/"mapped.v"),
                corners={tag:{k:v for k,v in data.items() if k!="banks"} for tag,data in rows.items()})


if __name__ == "__main__":
    tt = Path(os.environ["SKY130HD"]).resolve() / (screen.PREFIX + screen.CORNERS[0] + ".lib")
    out = []
    for groups in ([4],[5],[2,3],[3,3],[2,2,2]):
        row = screen_one(groups,tt)
        out.append(row)
        print(groups,row["flops"],row["corners"]["tt"],flush=True)
    screen.dump(HERE/"deep.json",out)
