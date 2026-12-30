"""Elaborate a combinational RTL top and map its data paths to SKY130 HD gates."""

from collections import Counter
import json
from pathlib import Path
import re
import subprocess

import networkx as nx

from . import map as mapper, sizes


LOWERINGS = ("abc", "csa", "majority")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")


def read_rtl(rtl: list[Path], top: str) -> str:
    """Return the Yosys elaboration commands shared by mapping and proof."""
    if not IDENTIFIER.fullmatch(top):
        raise ValueError(f"unsupported top module name {top!r}")
    if not rtl:
        raise ValueError("expected at least one RTL file")
    sources = []
    for path in rtl:
        source = str(path.resolve(strict=True))
        if any(c in source for c in '"\r\n'):
            raise ValueError(f"unsupported RTL path {source!r}")
        sources.append(f'"{source}"')
    return f"""read_verilog -sv {' '.join(sources)}
hierarchy -check -top {top}
proc
flatten
check -assert -noinit
"""


def interface(top: str, module: dict) -> dict:
    """Pack ports in declaration order, least-significant bit first within each port."""
    result = dict(top=top, inputs=[], outputs=[], ports=[])
    for name, port in module["ports"].items():
        if not IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsupported port name {name!r}")
        direction = port["direction"]
        if direction not in ("input", "output"):
            raise ValueError(f"unsupported {direction} port {name}")
        flat = result[direction + "s"]
        width = len(port["bits"])
        bits = [f"{direction[0]}{len(flat) + i}" for i in range(width)]
        flat.extend(bits)
        # Yosys reports the lower index as offset even for ascending ranges.
        result["ports"].append(dict(name=name, direction=direction, width=width,
                                    offset=port.get("offset", 0), upto=bool(port.get("upto")),
                                    signed=bool(port.get("signed")), bits=bits))
    if not result["inputs"] or not result["outputs"]:
        raise ValueError("expected at least one input and one output bit")
    return result


def validate_rtl(module, out: Path, filename: str):
    """Check the elaborated RTL before optimizations can discard state or unknowns."""
    if module.get("memories") or "blackbox" in module.get("attributes", {}):
        raise ValueError("expected combinational logic without memories or black boxes")
    check_defaults = False
    for cell in module["cells"].values():
        kind = cell["type"]
        if (not kind.startswith("$") or kind.startswith(("$mem", "$tribuf", "$fsm", "$sr"))
                or "dff" in kind.lower() or "latch" in kind.lower() or kind in ("$ff", "$_FF_")):
            raise ValueError(f"unsupported cell {kind} in combinational RTL")
        for pin, bits in cell["connections"].items():
            # proc uses X for an exhaustive case's default. An explicit X
            # default or a partial unique case can produce the same cell.
            if "x" in bits and kind == "$pmux" and pin == "A" and "z" not in bits:
                check_defaults = True
            elif "x" in bits or "z" in bits:
                raise ValueError(f"unknown or high-impedance input to {kind}")
    port_nets(module)
    if check_defaults:
        outputs = [name for name, port in module["ports"].items() if port["direction"] == "output"]
        commands = [f"sat -set-def-inputs -set-any-undef {name} -show-ports" for name in outputs]
        _yosys(out, "defined", f"read_json {filename}\n" + "\n".join(commands) + "\n")
        log = (out / "defined.log").read_text()
        if log.count("SAT solving finished - no model found.") != len(outputs):
            raise ValueError(f"could not prove all outputs defined, see {out / 'defined.log'}")


def port_nets(module):
    """Read Yosys net IDs in packed order and reject bits with no physical driver."""
    inputs, outputs = [], []
    for name, port in module["ports"].items():
        for i, bit in enumerate(port["bits"]):
            if not isinstance(bit, int):
                index = port.get("offset", 0) + (len(port["bits"]) - 1 - i if port.get("upto") else i)
                if bit in ("0", "1"):
                    raise ValueError(f"constant output {name}[{index}] needs a physical tie cell")
                raise ValueError(f"unknown or high-impedance bit {name}[{index}]")
            (inputs if port["direction"] == "input" else outputs).append(bit)
    if len(set(inputs)) != len(inputs):
        raise ValueError("aliased input bits")
    return inputs, outputs


def read_graph(module):
    """Return the mapper graph with a distinct sink for each output bit."""
    inputs, outputs = port_nets(module)
    graph = nx.DiGraph()
    graph.add_nodes_from(inputs)
    gates = {}
    for cell in module["cells"].values():
        if cell["type"] == "$scopeinfo":
            continue
        kind = cell["type"].removeprefix(mapper.PREFIX)
        if kind not in mapper.DATA_LOGIC:
            raise ValueError(f"unsupported mapped cell {cell['type']}")
        pins = {pin: bit for pin, (bit,) in cell["connections"].items()}
        net = pins.pop(mapper.output_pin(kind))
        if net in gates or net in inputs:
            raise ValueError(f"multiple drivers for net {net}")
        if not all(isinstance(bit, int) for bit in (net, *pins.values())):
            raise ValueError(f"unexpected constant or unknown on mapped cell {kind}")
        gates[net] = kind, pins
        graph.add_edges_from((src, net) for src in pins.values())
    if set(graph) != set(inputs) | gates.keys() or not set(outputs) <= set(graph):
        raise ValueError("undriven mapped net")
    if not nx.is_directed_acyclic_graph(graph):
        raise ValueError("combinational loop in mapped logic")

    # A relay at the final boundary needs its own D net, even when an output
    # taps an input, another output or a value still used inside the circuit.
    counts = Counter(outputs)
    next_net = max(graph) + 1
    for i, net in enumerate(outputs):
        if net in inputs or graph.out_degree(net) or counts[net] > 1:
            gates[next_net] = mapper.BUFFER, {"A": net}
            graph.add_edge(net, next_net)
            outputs[i] = next_net
            next_net += 1
    if {net for net in gates if not graph.out_degree(net)} != set(outputs):
        raise ValueError("unused mapped gate")
    return graph, gates, inputs, outputs


def _yosys(out, name, script):
    try:
        mapper.yosys(out, name, script)
    except subprocess.CalledProcessError as error:
        raise ValueError(f"Yosys {name} failed, see {out / (name + '.log')}") from error


def synthesize(out: Path, rtl: list[Path], top: str, liberty: Path, *, lowering="abc"):
    """Return graph, gates, input nets, output nets and the packed interface.

    logic.json holds the mapped module before output buffers are added to the
    graph. interface.json lists unused inputs so callers can retain their bit
    positions in packed words.
    """
    if lowering not in LOWERINGS:
        raise ValueError(f"unknown lowering {lowering!r}")
    script = read_rtl(rtl, top) + "write_json rtl.json\n"
    out.mkdir(parents=True, exist_ok=True)
    _yosys(out, "elaborate", script)
    module = json.loads((out / "rtl.json").read_text())["modules"][top]
    ports = interface(top, module)
    validate_rtl(module, out, "rtl.json")
    areas = sizes.write_library(out, liberty)
    if lowering == "abc":
        # Keep the larger drives, delay cells and majority gates available to
        # the optimizer without changing the initial mapping library.
        excluded = sorted(areas.keys() - mapper.LOGIC)
        options = "".join(f" -dont_use {mapper.PREFIX}{kind}" for kind in excluded)
        _yosys(out, "synth", f"""read_json rtl.json
synth -top {top} -flatten -noabc
abc -liberty small.lib{options}
clean
write_json logic.json
""")
    else:
        from . import generic_arithmetic
        generic_arithmetic.lower(out, top, variant=lowering)
    mapped = json.loads((out / "logic.json").read_text())["modules"][top]
    if interface(top, mapped) != ports:
        raise ValueError("mapping changed the top-level ports")
    graph, gates, inputs, outputs = read_graph(mapped)
    ports["unused_inputs"] = [name for name, net in zip(ports["inputs"], inputs)
                              if not graph.out_degree(net)]
    (out / "interface.json").write_text(json.dumps(ports, indent=2) + "\n")
    return graph, gates, inputs, outputs, ports
