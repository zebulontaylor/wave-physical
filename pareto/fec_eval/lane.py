"""Measure a connected encoder, XOR channel and eight-slot receiver using mapped submodules."""

import argparse
from collections import Counter, defaultdict
import csv
import json
import math
import os
from pathlib import Path
import re
import sys

import audit
from audit import HERE, ROOT, screen

ARRAY = ROOT.parent / "wave-array"
FEC = ARRAY / "surfing/fec"
RTL = ARRAY / "build/fec"
WORK = audit.BUILD / "lane"
STAGES = {
    "fec_key4": (WORK / "key", "fec_key"),
    "fec_stream2": (ROOT / "build/pareto/fec/balanced/fec_stream2_d2_sized", "fec_stream2"),
    "fec_encode_group4": (RTL / "encoder/sta/group4_pipe_1000_drive", "fec_encode_group4"),
    "fec_eval_local": (audit.BUILD / "local", "fixture"),
}
SOURCES = [RTL / path for path in ("encoder/group4/fec_tx_group4.sv", "fold/fec_stripe2.sv",
                                   "balanced/fec8x30.sv", "eval/fec_eval_local.sv", "rx_lane/fec_lane.sv")]
SOURCES += [FEC / "key/interleaved/fec_key4.sv", FEC / "rx/fec_mask_dispatch.sv"]


def read(path):
    return json.loads(path.read_text())


def ports(module):
    for name, info in module["ports"].items():
        n = len(info["bits"])
        size = f"[{n-1}:0] " if n > 1 else ""
        yield info["direction"] + " wire " + size + name


def headers():
    result = []
    for block, (folder, top) in STAGES.items():
        mod = read(folder / "mapped.json")["modules"][top]
        interface = ", ".join(ports(mod))
        if top == "fixture":
            interface = interface.replace("output wire failed_q", "output wire failed")
        params = "#(parameter PIPELINED=1, WAVE_LATENCY=1)" if top != "fec_key" else ""
        result.append(f"module {block} {params}({interface}); endmodule")
    return "\n".join(result) + "\n"


def boundary():
    """Expose the two beat stores as data, address and enable ports. Retain the read flops."""
    body = (RTL / "rx_lane/fec_lane.sv").read_text()

    def replace(old, new, count=1):
        nonlocal body
        if body.count(old) != count:
            raise ValueError(f"changed storage interface at {old!r}")
        body = body.replace(old, new)

    replace("    output reg fault\n", """    input wire [79:0] read0, read1,
    output wire [79:0] write0, write1,
    output wire [9:0] wa0, ra0,
    output wire [7:0] wa1, ra1,
    output wire we0, we1, re,
    output reg fault
""", 2)
    replace("        .fault(rx_fault));", """        .read0(read0), .read1(read1), .write0(write0), .write1(write1),
        .wa0(wa0), .wa1(wa1), .ra0(ra0), .ra1(ra1), .we0(we0), .we1(we1), .re(re),
        .fault(rx_fault));""")
    replace("    reg [79:0] received [0:WORDS-1];\n    reg [79:0] masks [0:MASK_WORDS-1];", "")
    replace("                received[write_addr] <= data;\n", "")
    replace("                masks[mask_addr] <= delta;\n", "")
    replace("received_q <= received[read_addr];", "received_q <= read0;")
    replace("mask_q <= masks[COMPACT ? mask_read : read_addr];", "mask_q <= read1;")
    replace("    reg [79:0] received_q, mask_q;", """    reg [79:0] received_q, mask_q;
    assign wa0 = write_addr, wa1 = mask_addr[7:0], ra0 = read_addr, ra1 = mask_read[7:0];
    assign we0 = take && !rst, we1 = delta_valid && !rst, re = fetch && !rst;
    assign write0 = data, write1 = delta;""")
    return body


def shell():
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "headers.sv").write_text(headers())
    (WORK / "boundary.sv").write_text(boundary())
    tt = audit.libraries()["tt"]
    (WORK / "abc.constr").write_text("set_driving_cell sky130_fd_sc_hd__buf_2\nset_load 6.0\n")
    (WORK / "shell.ys").write_text(f'''read_verilog -sv -lib headers.sv
read_verilog -sv boundary.sv "{FEC}/rx/fec_mask_dispatch.sv"
synth -top fec_lane -flatten -noabc
dffunmap
dfflibmap -liberty "{tt}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -liberty "{tt}" -constr abc.constr
clean -purge
delete t:$scopeinfo
rename -enumerate
read_liberty -lib -ignore_miss_func "{tt}"
check -assert
tee -o stats.json stat -json -liberty "{tt}"
write_verilog -noattr -noexpr mapped.v
write_json mapped.json
''')
    screen.run(["yosys", "-Q", "shell.ys"], WORK, "yosys.log")


GROUPS = {"tx": "tx", "rx.check_input": "syndrome", "rx.check_correction": "recheck",
          "rx.key_solver": "key", "rx.evaluate": "evaluate"}


def strip_fixture(module):
    """Remove just the 313 input launches and the failed capture at the integration boundary."""
    ports = module["ports"]
    inputs = {b: (v, i) for k,v in ports.items() if k != "clk" and v["direction"] == "input"
              for i,b in enumerate(v["bits"])}
    failed = ports.pop("failed_q")
    cells = module["cells"]
    for name, cell in list(cells.items()):
        c = cell["connections"]
        if "CLK" not in c:
            continue
        if c["D"][0] in inputs:
            port, index = inputs.pop(c["D"][0])
            port["bits"][index] = c["Q"][0]
        elif c["Q"] == failed["bits"] and "failed" not in ports:
            ports["failed"] = dict(direction="output", bits=c["D"])
        else:
            continue
        if cell["type"] != screen.PREFIX + "dfxtp_1":
            raise ValueError("unexpected launch or capture type")
        del cells[name]
    if inputs or "failed" not in ports:
        raise ValueError("missing fixture flops")


def connect():
    top = read(WORK / "mapped.json")["modules"]["fec_lane"]
    cells, labels = {}, {}
    inputs, outputs = [], []
    wires = {top["ports"]["clk"]["bits"][0]: "clk", "0": "zero", "1": "one"}
    blocks = {n:c for n,c in top["cells"].items() if c["type"] in STAGES}
    if set(blocks) != set(GROUPS):
        raise ValueError("lane structure changed")

    def wire(bit):
        return wires.get(bit, "w" + str(bit))

    for port, info in top["ports"].items():
        if port == "clk":
            continue
        for i,bit in enumerate(info["bits"]):
            name = f"io_{port}_{i}"
            if info["direction"] == "input":
                pins = {"CLK":"clk", "D":f"source[{len(inputs)}]", "Q":wire(bit)}
                inputs.append(name)
            elif port in ("tx_data", "tx_valid", "last", "out_valid", "corrected", "failed", "fault"):
                outputs.append(wire(bit))
                continue
            else:
                pins = {"CLK":"clk", "D":wire(bit), "Q":name}
                outputs.append(name)
            cells[name] = ["dfxtp_1", pins]
            labels[name] = port

    def insert(group, module, mapping):
        titles = {}
        for name, net in module["netnames"].items():
            if not name.startswith(("_", "$")):
                for bit in net["bits"]:
                    titles[bit] = name
        for i,cell in enumerate(module["cells"].values()):
            kind = cell["type"]
            if kind in STAGES or kind == "$scopeinfo":
                continue
            if not kind.startswith(screen.PREFIX):
                raise ValueError(kind)
            pins = {}
            for pin, bits in cell["connections"].items():
                b, = bits
                pins[pin] = mapping.get(b, f"{group}w{b}")
            inst = group + "_" + str(i)
            cells[inst] = [kind.removeprefix(screen.PREFIX), pins]
            if "CLK" in pins:
                labels[inst] = titles.get(cell["connections"]["Q"][0], "?")

    insert("shell", top, {b:wire(b) for net in top["netnames"].values() for b in net["bits"]} | wires)
    for instance, block in blocks.items():
        folder, key = STAGES[block["type"]]
        module = read(folder / "mapped.json")["modules"][key]
        if key == "fixture":
            strip_fixture(module)
        mapping = {"0":"zero", "1":"one"}
        for port, info in module["ports"].items():
            to = block["connections"].get(port)
            if not to and port == "out_tag":
                continue
            if not to or len(info["bits"]) != len(to):
                raise ValueError(f"width mismatch at {instance}/{port}")
            for b, pin in zip(info["bits"], to):
                if mapping.setdefault(b, wire(pin)) != wire(pin):
                    raise ValueError(f"aliased port {instance}/{port}")
        insert(GROUPS[instance], module, mapping)
        del module
    return cells, labels, inputs, outputs


def serialize(cells, labels, inputs, outputs):
    nets, drivers, sinks = set(), {}, set()
    for name, (kind, ports) in cells.items():
        for pin, wire in ports.items():
            if wire.startswith("source[") or wire in ("clk", "zero", "one"):
                continue
            nets.add(wire)
            if pin in ("Q", "X", "Y"):
                if wire in drivers:
                    raise ValueError(f"multiple drivers at {wire}")
                drivers[wire] = name
            else:
                sinks.add(wire)
    if sinks - drivers.keys():
        raise ValueError(f"floating nets {list(sinks - drivers.keys())[:10]}")
    with (WORK / "connected.v").open("w") as out:
        out.write(f"""module connected(clk, source, observed);
    input clk;
    input [{len(inputs)-1}:0] source;
    output [{len(outputs)-1}:0] observed;
    wire zero, one;
    assign zero = 1'b0;
    assign one = 1'b1;
""")
        for net in sorted(nets):
            out.write(f"    wire {net};\n")
        for name, (kind, ports) in cells.items():
            pins = ", ".join(f".{pin}({wire})" for pin, wire in ports.items())
            out.write(f"    {screen.PREFIX}{kind} {name} ({pins});\n")
        for i,wire in enumerate(outputs):
            out.write(f"    assign observed[{i}] = {wire};\n")
        out.write("endmodule\n")
    screen.dump(WORK / "labels.json", labels)


def timing(full=False):
    script = (audit.BUILD / "local/measure.tcl").read_text()
    if not full:
        script = script.split("report_pulse_width_checks")[0]
        script += "report_checks -path_delay max -group_path_count 300 -digits 6 -format end > top.rpt\n"
    (WORK / "sta.tcl").write_text(script)
    screen.run(["sta", "-threads", "1", "-no_init", "-exit", "sta.tcl"], WORK, "sta.log",
               LIB=str(audit.libraries()["tt"]), NETLIST="connected.v", TOP="connected",
               INTERNAL="0", PARASITICS="")
    print((WORK / "critical.rpt").read_text().split("Path Type: max")[-1], flush=True)
