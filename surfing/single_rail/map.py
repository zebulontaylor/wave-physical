"""Map dot4 onto static HD gates and cut the data graph into latch or pulse relay banks."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

import networkx as nx

if __package__:
    from . import sizes
else:
    import sizes

PREFIX = "sky130_fd_sc_hd__"
TT = PREFIX + "tt_025C_1v80.lib"
RTL = Path(__file__).resolve().parents[3] / "wave-array/rtl/dot4.sv"
INPUTS = [f"{port}{i}" for port in "ab" for i in range(16)]
OUTPUTS = [f"sum{i}" for i in range(10)]
LATCH = "dlxtp_1"
RELAY = "pulse_relay"
BUFFER = "clkbuf_4"
DELAYS = {"clkdlybuf4s25_1", "dlygate4sd3_1"}
LOGIC = {"and2_1", "nand2_1", "nor2_1", "xor2_1", "xnor2_1",
         "a22oi_1", "o22ai_1", "inv_1", BUFFER}
# The explicit compressor rewrite uses maj3. Keep the synthesis library fixed.
REWRITTEN_LOGIC = {"maj3_1"}
DATA_LOGIC = LOGIC | REWRITTEN_LOGIC | sizes.BASE.keys()
SOURCE = """module dot(input [15:0] a,b,output [9:0] sum);
wire [31:0] products;
dot4_products p(a,b,products);
dot4_reduce r(products,sum);
endmodule
"""


def output_pin(kind):
    if kind == LATCH:
        return "Q"
    kind = sizes.BASE.get(kind, kind)
    return "X" if kind in {"and2_1", "xor2_1", "maj3_1", BUFFER, RELAY} | DELAYS else "Y"


def yosys(out, name, script):
    (out / f"{name}.ys").write_text(script)
    subprocess.run(["yosys", "-ql", f"{name}.log", f"{name}.ys"], cwd=out, check=True)


def synthesize(out, liberty):
    # ABC requires a buffer even when it never inserts one in the data path.
    header, *blocks = re.split(r'(?=^    cell \(")', liberty.read_text(), flags=re.M)
    selected = {block.split('"')[1].removeprefix(PREFIX): block for block in blocks}
    (out / "small.lib").write_text(header + "".join(selected[k] for k in sorted(LOGIC)) + "\n}\n")
    (out / "source.v").write_text(SOURCE)
    yosys(out, "synth", f"""read_verilog -sv "{RTL}" source.v
synth -top dot -flatten -noabc
abc -liberty small.lib
clean
write_json logic.json
""")
    # Keep the delay cells available for proof of later edits, outside ABC's mapping set.
    (out / "small.lib").write_text(header + "".join(selected[k] for k in sorted(LOGIC | DELAYS)) + "\n}\n")
    return read_graph(out)


def read_graph(out):
    """Read the mapped dot module and validate its combinational drivers and sinks."""
    module = json.loads((out / "logic.json").read_text())["modules"]["dot"]
    ports = module["ports"]
    inputs = ports["a"]["bits"] + ports["b"]["bits"]
    outputs = ports["sum"]["bits"]
    graph = nx.DiGraph()
    graph.add_nodes_from(inputs)
    gates = {}
    for cell in module["cells"].values():
        if cell["type"] == "$scopeinfo":
            continue
        kind = cell["type"].removeprefix(PREFIX)
        pins = {pin: bit for pin, (bit,) in cell["connections"].items()}
        net = pins.pop(output_pin(kind))
        if kind not in DATA_LOGIC or net in gates:
            raise ValueError(f"unexpected driver {kind} for {net}")
        gates[net] = kind, pins
        graph.add_edges_from((src, net) for src in pins.values())
    sinks = {net for net in graph if not graph.out_degree(net)}
    if set(graph) != set(inputs) | gates.keys() or set(outputs) != sinks:
        raise ValueError("unconnected or unexpected logic nets")
    return graph, gates, inputs, outputs


def cut(graph, stages, limit=None):
    """Minimize the number of distinct nets live across each boundary."""
    order = list(nx.topological_sort(graph))
    depth = {}
    for net in order:
        depth[net] = max((depth[p] + 1 for p in graph.predecessors(net)), default=0)
    longest = max(depth.values())
    if not 1 <= stages <= longest:
        raise ValueError(f"expected 1 to {longest} stages")
    if limit is None:
        limit = (longest + stages - 1) // stages
    if limit < 1 or limit * stages < longest:
        raise ValueError(f"need at least {longest} levels across the stages")

    # A vertex on the source side means its stage is later than bank i.
    # A net pays once per bank, even when multiple consumers need its value.
    flow = nx.DiGraph()
    flow.add_nodes_from(["first", "last"])
    hard = len(order) * stages + 1

    def require(left, right):
        flow.add_edge(left, right, capacity=hard)

    for net in order:
        for i in range(stages - 1):
            here = (net, i)
            live = (net, i, "live")
            if i:
                require(here, (net, i - 1))
            if not depth[net]:
                require(here, "last")
            if not graph.out_degree(net):
                require("first", live)
            for consumer in graph.successors(net):
                require(here, (consumer, i))
                require((consumer, i), live)
            flow.add_edge(live, here, capacity=1)

        # A path of limit+1 gates must cross at least one bank.
        ancestors = {net}
        for _ in range(limit):
            ancestors = {p for n in ancestors for p in graph.predecessors(n) if depth[p]}
        for ancestor in sorted(ancestors):
            require("first", (net, 0))
            for i in range(stages - 2):
                require((ancestor, i), (net, i + 1))
            require((ancestor, stages - 2), "last")

    cost, (later, _) = nx.minimum_cut(flow, "first", "last")
    if cost >= hard:
        raise ValueError("no feasible cut")
    stage = {net: sum((net, i) in later for i in range(stages - 1)) for net in order}
    return stage, limit, cost


def buffer_tree(cells, stage, port, branches, prefix=""):
    root = f"{prefix}root{stage}"
    cells.append(dict(name=f"{prefix}clk{stage}", type=BUFFER, stage=stage, pins=dict(A=port, X=root)))
    leaves = [f"{prefix}leaf{stage}_{k}" for k in range(branches)]
    for k, leaf in enumerate(leaves):
        cells.append(dict(name=f"{prefix}buf{stage}_{k}", type=BUFFER, stage=stage,
                          pins=dict(A=root, X=leaf)))
    return leaves


def assemble(graph, gates, inputs, outputs, stages, limit, pulse=False, *, assignment=None,
             interface=None):
    input_names, output_names = INPUTS, OUTPUTS
    if interface is not None:
        input_names, output_names = interface["inputs"], interface["outputs"]
        if len(input_names) != len(inputs) or len(output_names) != len(outputs):
            raise ValueError("port widths disagree with mapped graph")
    if assignment is None:
        stage, limit, cost = cut(graph, stages, limit)
    else:
        order = list(nx.topological_sort(graph))
        if (set(assignment) != set(order)
                or any(not isinstance(assignment[n], int) or assignment[n] not in range(stages)
                       for n in order)
                or any(assignment[n] for n in inputs)
                or any(assignment[a] > assignment[b] for a, b in graph.edges)):
            raise ValueError("invalid bank assignment")
        stage = {n: assignment[n] for n in order}
        # Dead primary inputs stay in the port list but never cross a boundary.
        cost = sum((stages - 1 if n in outputs else
                    max((stage[c] for c in graph.successors(n)), default=stage[n])) - stage[n]
                   for n in order)
    wires = dict(zip(inputs, input_names))
    result = dict(zip(outputs, output_names))
    phases = [f"phase{i}" for i in range(stages)]
    evaluates = [f"eval{i}" for i in range(stages)] if pulse else []
    boundary = RELAY if pulse else LATCH
    count = "relays" if pulse else "latches"
    cells = []
    depths = dict.fromkeys(inputs, 0)
    banks = []
    for i, phase in enumerate(phases):
        for net in stage:
            if net not in gates or stage[net] != i:
                continue
            kind, sources = gates[net]
            pins = {pin: wires[src] for pin, src in sources.items()}
            wires[net] = pins[output_pin(kind)] = f"n{net}"
            depths[net] = 1 + max(depths[src] for src in sources.values())
            cells.append(dict(name=f"g{net}", type=kind, stage=i, pins=pins))

        crossing = [net for net in wires
                    if net in result or any(stage[c] > i for c in graph.successors(net))]
        if not crossing:
            raise ValueError(f"empty bank {i}")
        # Use two buffer levels and distribute at most eight loads per leaf.
        branches = (len(crossing) + 7) // 8
        leaves = buffer_tree(cells, i, phase, branches)
        if pulse:
            eval_leaves = buffer_tree(cells, i, evaluates[i], branches, "e")
        if interface is None:
            # Legacy dot archives include depths of internal wires left in
            # earlier banks. Replay checks the entire design.json record.
            depth = max(depths.values())
        else:
            depth = max((depths[n] for n in stage if stage[n] == i), default=0)
        banks.append({"depth": depth, count: len(crossing)})
        for k, net in enumerate(crossing):
            q = result[net] if i == stages - 1 else f"q{i}_{net}"
            leaf = k % branches
            if pulse:
                pins = dict(D=wires[net], E=eval_leaves[leaf], FAST=leaves[leaf], X=q)
            else:
                pins = dict(D=wires[net], GATE=leaves[leaf], Q=q)
            cells.append(dict(name=f"l{i}_{net}", type=boundary, stage=i, pins=pins))
            wires[net] = q
            depths[net] = 0
    if limit is None:
        limit = max(b["depth"] for b in banks)
    bank_count = sum(b[count] for b in banks)
    if bank_count != cost + len(outputs) or max(b["depth"] for b in banks) > limit:
        raise ValueError("cut and emitted banks disagree")
    design = dict(inputs=input_names, outputs=output_names, phases=phases, cells=cells, banks=banks,
                  depth_limit=limit)
    if pulse:
        design["evaluates"] = evaluates
    return design


def verilog(top, inputs, outputs, cells):
    ports = inputs + outputs
    nets = sorted({net for c in cells for net in c["pins"].values()} - set(ports))
    lines = [f"module {top}({', '.join(ports)});", "  input " + ", ".join(inputs) + ";",
             "  output " + ", ".join(outputs) + ";"]
    if nets:
        lines.append("  wire " + ", ".join(nets) + ";")
    for c in cells:
        pins = ", ".join(f".{pin}({net})" for pin, net in c["pins"].items())
        master = RELAY if c["type"] == RELAY else PREFIX + c["type"]
        lines.append(f"  {master} {c['name']} ({pins});")
    return "\n".join(lines + ["endmodule", ""])


def emit(out, design):
    cells = design["cells"]
    controls = design["phases"] + design.get("evaluates", [])
    (out / "mapped.v").write_text(verilog("dot4_sr", design["inputs"] + controls,
                                         design["outputs"], cells))
    inputs = design["inputs"]
    for i in range(len(design["phases"])):
        bank = [c for c in cells if c["stage"] == i]
        data = [c for c in bank if c["name"].startswith("g")]
        boundary = [c for c in bank if c["type"] in (LATCH, RELAY)]
        outputs = [c["pins"]["D"] for c in boundary]
        name = f"stage{i}"
        (out / f"{name}.v").write_text(verilog(name, inputs, outputs, data))
        inputs = [c["pins"][output_pin(c["type"])] for c in boundary]


def collapsed(design):
    """Expose the packed dot operands and treat each boundary cell as a wire."""
    ports = [f".{port}{i}({port}[{i}])" for port, width in (("a", 16), ("b", 16), ("sum", 10))
             for i in range(width)]
    ports.extend(f".{phase}(1'b0)" for phase in design["phases"] + design.get("evaluates", []))
    if "evaluates" in design:
        signature = f"{RELAY}(input D,E,FAST,output X)"
        pin = "X"
    else:
        signature = f"{PREFIX}{LATCH}(input D,GATE,output Q)"
        pin = "Q"
    return f"""module {signature};
assign {pin} = D;
endmodule
module dot(input [15:0] a,b,output [9:0] sum);
dot4_sr dut({', '.join(ports)});
endmodule
"""


def prove(out, design, liberty=None):
    (out / "collapsed.v").write_text(collapsed(design))
    lib = liberty or "small.lib"
    if (out / "source.v").read_text() != SOURCE:
        from . import compact
        compact.prove_reference(out)
    yosys(out, "proof", f"""read_verilog -sv "{RTL}" source.v
synth -top dot -flatten -noabc
abc -g NAND
write_blif -noalias ref.blif
design -reset
read_liberty -ignore_miss_func "{lib}"
read_verilog mapped.v collapsed.v
synth -top dot -flatten -noabc
check -assert
write_blif -noalias mapped.blif
""")
    cec(out, "ref.blif", "mapped.blif", "cec.log")


def cec(out, reference, candidate, log, *, timeout=None):
    result = subprocess.run(["yosys-abc", "-c", f"cec {reference} {candidate}"], cwd=out,
                            capture_output=True, text=True, check=True, timeout=timeout)
    (out / log).write_text(result.stdout + result.stderr)
    if not re.search(r"^Networks are equivalent(?: after structural hashing)?\.", result.stdout, re.M):
        raise ValueError("ABC did not prove equivalence")


def evaluate(design, word, *, nets=False, reset=False):
    """Return boundary inputs or all settled nets for a | (b << 16).

    With reset=True, force relay outputs low and evaluate downstream logic
    from those zeros. The boundary inputs still give the values on D.
    """
    if not 0 <= word < 1 << len(design["inputs"]):
        raise ValueError("input word does not fit")
    values = {net: (word >> i) & 1 for i, net in enumerate(design["inputs"])}
    values.update(dict.fromkeys(design["phases"] + design.get("evaluates", []), 0))
    bits = {}
    for cell in design["cells"]:
        kind = sizes.BASE.get(cell["type"], cell["type"])
        pins = cell["pins"]
        if kind == BUFFER or kind in DELAYS:
            value = values[pins["A"]]
        elif kind in (LATCH, RELAY):
            bits[cell["name"]] = values[pins["D"]]
            value = 0 if reset and kind == RELAY else bits[cell["name"]]
        elif kind == "inv_1":
            value = 1 - values[pins["A"]]
        elif kind == "maj3_1":
            value = int(sum(values[pins[p]] for p in ("A", "B", "C")) >= 2)
        elif kind in ("a22oi_1", "o22ai_1"):
            a, b, c, d = (values[pins[p]] for p in ("A1", "A2", "B1", "B2"))
            value = 1 - ((a & b) | (c & d) if kind == "a22oi_1" else (a | b) & (c | d))
        else:
            a, b = values[pins["A"]], values[pins["B"]]
            value = {"and2_1": a & b, "nand2_1": 1 - (a & b), "nor2_1": 1 - (a | b),
                     "xor2_1": a ^ b, "xnor2_1": 1 - (a ^ b)}[kind]
        values[pins[output_pin(kind)]] = value
    return values if nets else bits


def compile_dot(out, liberty, stages, depth=None, pulse=False):
    out.mkdir(parents=True, exist_ok=True)
    if (out / "design.json").exists():
        raise FileExistsError(f"choose a fresh output directory instead of {out}")
    design = assemble(*synthesize(out, liberty), stages, depth, pulse)
    emit(out, design)
    prove(out, design)
    design["sha256"] = {p.name: sha256(p.read_bytes()).hexdigest()
                        for p in (RTL, liberty, out / "mapped.v")}
    (out / "design.json").write_text(json.dumps(design, indent=2) + "\n")
    return design


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / TT)
    parser.add_argument("--stages", type=int, default=3)
    parser.add_argument("--depth", type=int, help="maximum gates per stage")
    parser.add_argument("--pulse", action="store_true", help="use FAST relays with separate evaluation trees")
    args = parser.parse_args()
    design = compile_dot(args.out, args.liberty, args.stages, args.depth, args.pulse)
    print(design["banks"])
    print(Counter(c["type"] for c in design["cells"]))


if __name__ == "__main__":
    main()
