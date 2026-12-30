"""Generate matching SKY130 HD Liberty conditions and Verilog propagation paths."""

from __future__ import annotations

from itertools import product
from pathlib import Path
import re


# The three OpenROAD libraries indent each group four spaces deeper. Match
# whole groups so a related_pin in internal_power never becomes a delay path.
CELL = re.compile(r'^    cell \("(sky130_fd_sc_hd__\w+)"\) \{.*?^    \}', re.M | re.S)
PIN = re.compile(r'^        pin \("(\w+)"\) \{(.*?)^        \}', re.M | re.S)
ARC = re.compile(r'^            timing \(\) \{.*?^            \}', re.M | re.S)


def _attribute(group, key):
    values = re.findall(rf'\b{key}\s*:\s*"([^"]+)"\s*;', group)
    if len(values) != 1:
        raise ValueError(f"expected one {key}, found {values}")
    return values[0]


def _conditions(inputs, function):
    """Map each expected (pin, sense) to its Verilog and SDF condition."""
    # These one-bit sums of products have the same syntax in both languages.
    term = r"\(!?\w+(?:&!?\w+)*\)"
    if not re.fullmatch(rf"{term}(?:\s*\|\s*{term})*", function):
        raise ValueError(f"unsupported function {function}")
    terms = [part.strip()[1:-1].split("&") for part in function.split("|")]
    literals = {literal for part in terms for literal in part}
    if {literal.lstrip("!") for literal in literals} != set(inputs):
        raise ValueError(f"function {function} disagrees with input pins {inputs}")
    if len(literals) == len(inputs):
        return {(pin, "positive_unate" if pin in literals else "negative_unate"): ""
                for pin in inputs}

    # Selecting A1 instead of A0 reverses the output sense on an inverting mux.
    if inputs == ["A0", "A1", "S"] and function == "(!A0&!S) | (!A1&S)":
        return {("A0", "negative_unate"): "", ("A1", "negative_unate"): "",
                ("S", "negative_unate"): "A0 == 1'b0 && A1 == 1'b1",
                ("S", "positive_unate"): "A0 == 1'b1 && A1 == 1'b0"}

    # Recognize their full minterm sets before attaching parity conditions.
    if len(inputs) not in (2, 3):
        raise ValueError(f"unsupported mixed polarity function {function}")
    minterms = {frozenset(part) for part in terms}
    inverted = frozenset("!" + pin for pin in inputs) in minterms
    parity = 0 if inverted else 1
    expected = {frozenset(pin if bit else "!" + pin for pin, bit in zip(inputs, bits))
                for bits in product((0, 1), repeat=len(inputs)) if sum(bits) % 2 == parity}
    if minterms != expected:
        raise ValueError(f"unsupported mixed polarity function {function}")

    conditions = {}
    for pin in inputs:
        others = [other for other in inputs if other != pin]
        for sense in ("positive_unate", "negative_unate"):
            odd = inverted != (sense == "negative_unate")
            if len(others) == 1:
                condition = f"{others[0]} == 1'b{int(odd)}"
            else:
                condition = (" != " if odd else " == ").join(others)
            conditions[pin, sense] = condition
    return conditions


def _model(name, cell):
    pins = dict(PIN.findall(cell))
    if len(pins) != len(re.findall(r"\bpin\s*\(", cell)):
        raise ValueError("duplicate or unrecognized pin")
    inputs, outputs = [], []
    for pin, group in pins.items():
        direction = _attribute(group, "direction")
        if direction == "input":
            inputs.append(pin)
        elif direction == "output":
            outputs.append(pin)
        else:
            raise ValueError(f"unsupported {direction} pin {pin}")
    ports = f"input {', '.join(inputs)}"
    if name.endswith("__diode_2") and inputs == ["DIODE"] and not outputs:
        return cell, f"module {name}({ports});\nendmodule"
    if len(outputs) != 1 or not inputs or re.search(r"\bthree_state\s*:", cell):
        raise ValueError("expected a single driven output")
    output = outputs[0]
    group = pins[output]
    function = _attribute(group, "function")
    if re.fullmatch(r"sky130_fd_sc_hd__dfxtp_\d+", name):
        if (inputs != ["CLK", "D"] or output != "Q" or function != "IQ"
                or _attribute(cell, "clocked_on") != "CLK" or _attribute(cell, "next_state") != "D"
                or 'ff ("IQ","IQ_N")' not in cell or re.search(r'\b(clear|preset)\s*:', cell)):
            raise ValueError("expected a positive-edge D flip-flop")
        behavior = "reg sample;\n    always @(posedge CLK) sample <= D;\n    assign Q = sample;"
        timing = "rising_edge"
        conditions = {("CLK", "non_unate"): ""}
    else:
        if re.search(r"\b(ff|latch|statetable)\s*\(", cell):
            raise ValueError("unsupported sequential cell")
        behavior = f"assign {output} = {function};"
        timing = "combinational"
        conditions = _conditions(inputs, function)

    paths = []

    def tag(match):
        arc = match[0]
        pin, sense = _attribute(arc, "related_pin"), _attribute(arc, "timing_sense")
        if (_attribute(arc, "timing_type") != timing or (pin, sense) not in conditions
                or re.search(r"\b(when|sdf_cond)\s*:", arc)):
            raise ValueError(f"unexpected timing arc {pin} -> {output} ({sense})")
        condition = conditions.pop((pin, sense))
        path = "(posedge CLK => (Q : D))" if timing == "rising_edge" else f"({pin} => {output})"
        if condition:
            path = f"if ({condition}) {path}"
            arc = arc.replace("timing () {", f'timing () {{\n                sdf_cond : "{condition}";')
        paths.append(f"        {path} = (1, 1);")
        return arc

    tagged, count = ARC.subn(tag, group)
    if conditions or count != len(re.findall(r"\btiming\s*\(", group)):
        raise ValueError(f"missing or unrecognized timing arcs {list(conditions)}")
    model = "\n".join([f"module {name}({ports}, output {output});", f"    {behavior}",
                       "    specify", *paths, "    endspecify", "endmodule"])
    return cell.replace(group, tagged), model


def generate(lib: Path, kinds: set[str]) -> tuple[str, str]:
    """Return a tagged Liberty copy and 1 ps default models for the requested cell names."""
    models = {}

    def model(match):
        name = match[1]
        if name not in kinds:
            return match[0]
        if name in models:
            raise ValueError(f"{lib}: duplicate cell {name}")
        try:
            tagged, models[name] = _model(name, match[0])
        except ValueError as exc:
            raise ValueError(f"{lib}: {name}: {exc}") from exc
        return tagged

    tagged = CELL.sub(model, lib.read_text())
    missing = kinds - models.keys()
    if missing or not models:
        raise ValueError(f"{lib}: missing cells {sorted(missing)}")
    return tagged, "`timescale 1ps/1fs\n\n" + "\n\n".join(models.values()) + "\n"
