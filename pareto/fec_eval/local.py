"""Retimed correction maps, with early root counting and local copies of heavily loaded registers."""

from copy import deepcopy
from collections import defaultdict
import json
from math import ceil

from eval.generate import chien_rows, corrector, parity


def chien_pipe(group=5):
    lines = ["""module fec_chien_pipe(
    input wire clk,
    input wire [309:0] data,
    output reg [239:0] result
);
    reg [309:0] data_q;"""]
    mid, outputs = [], []
    for row in chien_rows():
        first = len(mid)
        mid.extend(parity("data_q", row[i:i+group]) for i in range(0, len(row), group))
        outputs.append(parity("mid", list(range(first, len(mid)))))
    lines += [f"    reg [{len(mid)-1}:0] mid;", "    always @(posedge clk) begin", "        data_q <= data;"]
    for signal, exprs in (("mid", mid), ("result", outputs)):
        lines.extend(f"        {signal}[{i}] <= {e};" for i, e in enumerate(exprs))
    return "\n".join(lines + ["    end", "endmodule", ""])


def local_eval():
    rtl = corrector().replace("output wire hit, bad,", "output wire hit, bad, early,")
    rtl = rtl.replace("    assign hit = roots[14];", """    assign early = roots[12];
    assign hit = roots[14];""")
    rtl = rtl.replace("    wire [7:0] roots, invalid;", "    wire [7:0] roots, invalid, early;")
    rtl = rtl.replace(".hit(roots[i]),", ".early(early[i]), .hit(roots[i]),")
    rtl = rtl.replace("    reg [6:0] left;", """    reg [3:0] phase4;
    reg [16:0] phase17;
    reg active;""")
    rtl = rtl.replace("input wire clk, rst, in_valid,", "input wire clk, rst, in_valid, key_failed,")
    rtl = rtl.replace("    reg [309:0] state;", """    reg [309:0] state, seed;
    reg load, discard;""")
    rtl = rtl.replace("        state <= in_valid ? first : advanced;", """        // The failed-key polynomial C=1, Omega=0 is unchanged by preweighting.
        seed <= first;
        load <= in_valid && !rst;
        discard <= key_failed;
        state <= load ? (discard ? 310'd1 : seed) : advanced;""")
    begin = rtl.index("        if (rst) begin")
    end = rtl.index("    end\n    generate", begin)
    rtl = rtl[:begin] + """        // The markers return together after lcm(4,17) = 68 clocks.
        phase4 <= load ? 1 : {phase4[2:0],phase4[3]};
        phase17 <= load ? 1 : {phase17[15:0],phase17[16]};
        if (rst) begin
            active <= 0;
            valid <= 0;
        end else begin
            active <= load || (active && !(phase4[3] && phase17[16]));
            valid <= {valid[DELAY-2:0], active};
        end
""" + rtl[end:]
    start = rtl.index("    always @(posedge clk) begin\n        root_count")
    stop = rtl.index("        bad <= |invalid;")
    return rtl[:start] + """    reg [1:0] pair0, pair1, pair2, pair3;
    reg [2:0] lo, hi;
    always @(posedge clk) begin
        pair0 <= early[0] + early[1];
        pair1 <= early[2] + early[3];
        pair2 <= early[4] + early[5];
        pair3 <= early[6] + early[7];
        lo <= pair0 + pair1;
        hi <= pair2 + pair3;
        root_count <= lo + hi;
""" + rtl[stop:]


def replicate(folder, limit=16):
    """Split loaded launch nets before ABC. Each copy keeps the same data and clock."""
    design = json.loads((folder / "logic.json").read_text())
    top = design["modules"]["fixture"]
    design["modules"] = {"fixture": top}
    cells, nets = top["cells"], top["netnames"]
    loads = defaultdict(list)
    for name, cell in cells.items():
        for port, direction in cell["port_directions"].items():
            if direction == "input":
                bit, = cell["connections"][port]
                loads[bit].append((name, port))
    next_bit = max(b for net in nets.values() for b in net["bits"] if type(b) == int) + 1
    copies = {}
    inputs = {b for p in top["ports"].values() if p["direction"] == "input" for b in p["bits"]}
    for n, cell in list(cells.items()):
        if cell["type"] != "sky130_fd_sc_hd__dfxtp_1":
            continue
        bit, = cell["connections"]["Q"]
        sinks = loads[bit]
        if cell["connections"]["D"][0] in inputs:
            continue
        if len(sinks) <= limit:
            continue
        label = next(k for k, v in nets.items() if not k.startswith("$") and bit in v["bits"])
        count = ceil(len(sinks)/limit)
        for i in range(1, count):
            key = f"replica_{next_bit}"
            copied = deepcopy(cell)
            copied["connections"]["Q"] = [next_bit]
            cells["launch_" + key] = copied
            nets[key] = dict(hide_name=0, bits=[next_bit], attributes={})
            for sink, pin in sinks[i::count]:
                cells[sink]["connections"][pin] = [next_bit]
            copies[key] = label
            next_bit += 1
    (folder / "copies.json").write_text(json.dumps(copies, indent=2))
    (folder / "split.json").write_text(json.dumps(design))


def verify_replication(folder):
    """Collapse each identical CLK/D pair and check every original port and cell connection."""
    before = json.loads((folder / "logic.json").read_text())["modules"]["fixture"]
    after = json.loads((folder / "split.json").read_text())["modules"]["fixture"]
    copies = json.loads((folder / "copies.json").read_text())
    extra = set(after["cells"]) - set(before["cells"])
    if (not copies or extra != {"launch_" + key for key in copies}
            or after["ports"] != before["ports"]):
        raise ValueError("unexpected replica inventory")
    flop = "sky130_fd_sc_hd__dfxtp_1"
    canonical = {}
    for cell in before["cells"].values():
        if cell["type"] == flop:
            pins = cell["connections"]
            signature = pins["CLK"][0], pins["D"][0]
            canonical[signature] = pins["Q"][0]
    aliases = {}
    for key, label in copies.items():
        cell = after["cells"]["launch_" + key]
        pins = cell["connections"]
        original = canonical.get((pins["CLK"][0], pins["D"][0]))
        if (cell["type"] != flop or original not in before["netnames"][label]["bits"]
                or pins["Q"] != after["netnames"][key]["bits"]):
            raise ValueError(f"invalid copied register {key}")
        aliases[pins["Q"][0]] = original
    for name, cell in before["cells"].items():
        candidate = after["cells"][name]
        wires = candidate["connections"]
        candidate["connections"] = {pin: [aliases.get(b, b) for b in bits] for pin, bits in wires.items()}
        if candidate != cell:
            raise ValueError(f"changed logic or fanin at {name}")
    return len(copies)
