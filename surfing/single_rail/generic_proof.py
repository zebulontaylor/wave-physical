"""Check relay boundaries and prove the emitted single-rail circuit against combinational RTL."""

from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from . import generic_arithmetic, generic_exhaustive, generic_frontend, map as mapper, pulse_groups, sizes


CEC_TIMEOUT = 60

# Yosys JSON strips the escape from a port such as \input. Restore it
# when writing Verilog, including the whitespace that ends the identifier.
KEYWORDS = frozenset("""
accept_on alias always always_comb always_ff always_latch and assert assign assume automatic
before begin bind bins binsof bit break buf bufif0 bufif1 byte
case casex casez cell chandle checker class clocking cmos config const constraint context continue
cover covergroup coverpoint cross deassign default defparam design disable dist do edge else end
endcase endchecker endclass endclocking endconfig endfunction endgenerate endgroup endinterface
endmodule endpackage endprimitive endprogram endproperty endspecify endsequence endtable endtask
enum event eventually expect export extends extern final first_match for force foreach forever fork
forkjoin function generate genvar global highz0 highz1 if iff ifnone ignore_bins illegal_bins
implements implies import incdir include initial inout input inside instance int integer interconnect
interface intersect join join_any join_none large let liblist library local localparam logic longint
macromodule matches medium modport module nand negedge nettype new nexttime nmos nor noshowcancelled
not notif0 notif1 null or output package packed parameter pmos posedge primitive priority program
property protected pull0 pull1 pulldown pullup pulsestyle_ondetect pulsestyle_onevent pure
rand randc randcase randsequence rcmos real realtime ref reg reject_on release repeat restrict
return rnmos rpmos rtran rtranif0 rtranif1 s_always s_eventually s_nexttime s_until s_until_with
scalared sequence shortint shortreal showcancelled signed small solve specify specparam static string
strong strong0 strong1 struct super supply0 supply1 sync_accept_on sync_reject_on table tagged task
this throughout time timeprecision timeunit tran tranif0 tranif1 tri tri0 tri1 triand trior trireg
type typedef union unique unique0 unsigned until until_with untyped use uwire var vectored virtual
void wait wait_order wand weak weak0 weak1 while wildcard wire with within wor xnor xor
""".split())


def _data_pins(kind):
    if kind == mapper.RELAY:
        return {"D"}
    base = sizes.BASE.get(kind, kind)
    if base in mapper.DELAYS or base in (mapper.BUFFER, "inv_1"):
        return {"A"}
    if base == "maj3_1":
        return {"A", "B", "C"}
    if base in ("a22oi_1", "o22ai_1"):
        return {"A1", "A2", "B1", "B2"}
    return {"A", "B"}


def check(design):
    """Require each data pin to see a launch or a gate in its own bank."""
    banks = design["banks"]
    inputs, outputs = design["inputs"], design["outputs"]
    ports = inputs + outputs + design["phases"] + design["evaluates"]
    if not inputs or not outputs or len(set(ports)) != len(ports):
        raise ValueError("expected distinct data and pulse ports")
    for cell in design["cells"]:
        name, kind, pins, stage = (cell[k] for k in ("name", "type", "pins", "stage"))
        if type(stage) is not int or stage not in range(len(banks)):
            raise ValueError(f"invalid bank at {name}")
        if kind not in mapper.DATA_LOGIC | mapper.DELAYS | {mapper.RELAY}:
            raise ValueError(f"unsupported master {kind} at {name}")
        expected = _data_pins(kind) | {mapper.output_pin(kind)}
        if kind == mapper.RELAY:
            expected.update(("E", "FAST"))
        if pins.keys() != expected:
            raise ValueError(f"invalid pins at {name}")
        if any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", net)
               for net in (name, *pins.values())):
            raise ValueError(f"invalid instance or net name at {name}")

    # Trace both trees independently. A swapped control is invisible to X = D.
    relays, _, loads = pulse_groups._trees(design)
    last = len(banks) - 1
    final = {c["pins"]["X"] for c in relays.values() if c["stage"] == last}
    if final != set(outputs):
        raise ValueError("expected one final relay per output")
    # The evaluator consumes cells in order. A relay advances its output to
    # the next bank even when the next load is another relay.
    stages = dict.fromkeys(inputs, 0)
    seen = set()
    for cell in design["cells"]:
        name, kind, pins, stage = (cell[k] for k in ("name", "type", "pins", "stage"))
        if kind == mapper.BUFFER and not name.startswith("g"):
            continue
        if kind != mapper.RELAY and not name.startswith("g"):
            raise ValueError(f"data instance must start with g at {name}")
        for pin in _data_pins(kind):
            net = pins[pin]
            if stages.get(net) != stage:
                raise ValueError(f"missing or mixed-stage data on {name}/{pin} from {net}")
        if kind == mapper.RELAY:
            if pins["D"] in seen:
                raise ValueError(f"duplicate relay for {pins['D']}")
            seen.add(pins["D"])
        net = pins[mapper.output_pin(kind)]
        stages[net] = stage + (kind == mapper.RELAY)
    for net in stages:
        if net not in inputs and net not in outputs and not loads.get(net):
            raise ValueError(f"unloaded net {net}")
    return [bank["relays"] for bank in banks]


def _netlists(design):
    inputs = design["inputs"]
    controls = design["phases"] + design["evaluates"]
    cells = design["cells"]
    yield "mapped.v", mapper.verilog("dot4_sr", inputs + controls, design["outputs"], cells)
    for stage in range(len(design["banks"])):
        bank = [c for c in cells if c["stage"] == stage]
        data = [c for c in bank if c["name"].startswith("g")]
        relays = [c for c in bank if c["type"] == mapper.RELAY]
        # A bypass is already an input port. Avoid redeclaring it as an output.
        outputs = [c["pins"]["D"] for c in relays if c["pins"]["D"] not in inputs]
        top = f"stage{stage}"
        if outputs:
            text = mapper.verilog(top, inputs, outputs, data)
        else:
            ports = ", ".join(inputs)
            text = f"module {top}({ports});\n  input {ports};\nendmodule\n"
        yield f"{top}.v", text
        inputs = [c["pins"]["X"] for c in relays]


def emit(out, design):
    """Write the physical netlist and each static cone between banks."""
    check(design)
    for name, text in _netlists(design):
        (out / name).write_text(text)


def collapsed(design, interface):
    """Repack the scalar ports in RTL declaration order, with each relay transparent."""
    ports, connections = [], []
    for port in interface["ports"]:
        name, width, low = port["name"], port["width"], port["offset"]
        if name in KEYWORDS:
            name = f"\\{name} "
        high = low + width - 1
        left, right = (low, high) if port["upto"] else (high, low)
        shape = f"[{left}:{right}] " if width != 1 or low else ""
        signed = "signed " if port["signed"] else ""
        ports.append(f"{port['direction']} {signed}{shape}{name}")
        for bit, wire in enumerate(port["bits"]):
            index = high - bit if port["upto"] else low + bit
            signal = f"{name}[{index}]" if shape else name
            connections.append(f".{wire}({signal})")
    controls = design["phases"] + design["evaluates"]
    connections.extend(f".{net}(1'b0)" for net in controls)
    instance = "dut"
    names = {port["name"] for port in interface["ports"]}
    while instance in names:
        instance += "_"
    return f"""module pulse_relay(input D, E, FAST, output X);
assign X = D;
endmodule
module settled({', '.join(ports)});
dot4_sr {instance}({', '.join(connections)});
endmodule
"""


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _cec(out, reference, candidate, log):
    try:
        mapper.cec(out, reference, candidate, log, timeout=CEC_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("ABC timed out comparing the emitted circuit") from exc
    if "non-driven nets" in (out / log).read_text():
        raise ValueError(f"ABC found undriven nets in {log}")


def _reference(out, rtl, interface, lowering):
    """Bind the proof to a fresh elaboration of the actual input sources."""
    top = interface["top"]
    mapper.yosys(out, "reference", generic_frontend.read_rtl(rtl, top) + "write_json proved_rtl.json\n")
    reference = json.loads((out / "proved_rtl.json").read_text())
    module = reference["modules"][top]
    ports = generic_frontend.interface(top, module)
    generic_frontend.validate_rtl(module, out, "proved_rtl.json")
    if any(interface.get(key) != value for key, value in ports.items()):
        raise ValueError("interface differs from RTL")
    if lowering not in generic_frontend.LOWERINGS:
        raise ValueError(f"unknown lowering {lowering}")
    if lowering == "abc":
        return ""
    if reference != json.loads((out / "rtl.json").read_text()):
        raise ValueError("arithmetic source differs from RTL")
    logic = json.loads((out / "logic.json").read_text())["modules"][top]
    if generic_frontend.interface(top, logic) != ports:
        raise ValueError("arithmetic ports differ from RTL")
    return f"""design -reset
read_liberty small.lib
read_json logic.json
synth -top {top} -flatten -noabc
check -assert
write_blif -noalias logic.blif
"""


def prove(out, design, rtl, interface, liberty, *, lowering="abc"):
    """Prove every output bit of mapped.v and save the inputs and result in proof.json."""
    (out / "proof.json").unlink(missing_ok=True)
    counts = check(design)
    if any(design[key] != interface[key] for key in ("inputs", "outputs")):
        raise ValueError("mapped ports differ from the interface")
    files = []
    for name, expected in (("design.json", design), ("interface.json", interface)):
        path = out / name
        if path.exists():
            if json.loads(path.read_text()) != expected:
                raise ValueError(f"stale {name}")
            files.append(name)
    for name, text in _netlists(design):
        if (out / name).read_text() != text:
            raise ValueError(f"{name} differs from the design")
        files.append(name)
    with TemporaryDirectory(dir=out) as tmp:
        sizes.write_library(Path(tmp), liberty)
        if (out / "small.lib").read_bytes() != (Path(tmp) / "small.lib").read_bytes():
            raise ValueError("small.lib differs from the supplied Liberty")

    source = _reference(out, rtl, interface, lowering)
    (out / "collapsed.v").write_text(collapsed(design, interface))
    top = interface["top"]
    mapper.yosys(out, "proof", f"""read_json proved_rtl.json
synth -top {top} -flatten -noabc
check -assert
select -assert-none t:$_DFF* t:$_DLATCH* t:$_FF* t:$mem*
abc -g NAND
clean
check -assert
write_blif -noalias ref.blif
{source}design -reset
read_liberty small.lib
read_verilog mapped.v collapsed.v
hierarchy -check -top settled
check -assert
select -assert-count {len(design['cells'])} dot4_sr/c:*
select -assert-count {sum(counts)} dot4_sr/t:pulse_relay
synth -top settled -flatten -noabc
check -assert
write_blif -noalias mapped.blif
""")
    files.extend(("small.lib", "collapsed.v", "reference.ys", "proved_rtl.json", "proof.ys",
                  "ref.blif", "mapped.blif", "cec.log"))
    result = dict(method="yosys-abc cec", top=top, lowering=lowering, input_bits=len(design["inputs"]),
                  output_bits=len(design["outputs"]), relays=counts,
                  rtl_sha256={str(path.resolve()): _digest(path) for path in rtl})
    reference = "ref.blif"
    if lowering != "abc":
        # Prove the original bit products and every compressor before
        # checking the lowered graph against all edits in mapped.v.
        result["arithmetic"] = generic_arithmetic.prove(out, top)
        reference = "logic.blif"
        files.extend(("rtl.json", "logic.json", "arithmetic.json", "logic.blif"))
        if result["input_bits"] <= 20:
            result["exhaustive"] = generic_exhaustive.prove(out, "ref.blif", "mapped.blif")
            files.extend(("miter.aig", "miter.aag", "exhaustive.log"))
    _cec(out, reference, "mapped.blif", "cec.log")
    hashes = {name: _digest(out / name) for name in files}
    hashes[liberty.name] = _digest(liberty)
    result["sha256"] = hashes
    (out / "proof.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
