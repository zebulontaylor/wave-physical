"""Write scalar physical pins and a packed adapter in the compiler's launch and capture order."""

from pathlib import Path
import json

from surfing.compile_io import clocking

LIMITS = json.loads(Path(clocking.__file__).with_name("clock_limits.json").read_text())


def adapter(macro, launch, capture):
    conns = [".clk(clk)", ".clear(clear)"]
    for prefix, bank, count in (("ext", "tx", launch), ("out", "captured", capture)):
        conns.extend(f".{prefix}{i}({bank}[{i}])" for i in range(count))
    bindings = ",\n        ".join(conns)
    return f"""module compiled_region (
    input wire clk, clear,
    input wire [{launch - 1}:0] tx,
    output wire [{capture - 1}:0] captured
);
    {macro} block (
        {bindings}
    );
endmodule
"""


def stub(macro, ports):
    declarations = ",\n    ".join(f"{direction} wire {name}" for name, direction in ports.items())
    return f"(* blackbox *) module {macro} (\n    {declarations}\n);\nendmodule\n"


def loads(graph, rc):
    """A pin's macro load excludes wires and cells that belong to its parent."""
    rows = {}
    for name, direction in graph["ports"].items():
        sinks = []
        for term, role in graph["nets"][name].items():
            if term == name or role != "input":
                continue
            inst, pin = term.split(":")
            kind = graph["cells"][inst][0]
            if name != "clear" and clocking.PINS.get(kind) != pin:
                raise ValueError(f"uncharacterized input load on {term}")
            sinks.append(kind)
        row = dict(rc[name], direction=direction, sinks=len(sinks))
        if direction == "input":
            # The RX clear terminals are custom transistors, outside HD Liberty.
            row["unknown_sinks"] = sum(k not in clocking.PINS for k in sinks)
            row["input_ff"] = {
                corner: round(row["cap_ff"] + sum(c["pin_ff"].get(k, 0) for k in sinks), 6)
                for corner, c in LIMITS.items()
            }
        rows[name] = row
    return rows


def liberty(name, area, pins, corner):
    lines = [f"library ({name}_{corner}) {{", "  delay_model : table_lookup;",
             '  time_unit : "1ns";', "  capacitive_load_unit (1,pf);",
             '  voltage_unit : "1V";', '  current_unit : "1mA";']
    for edge in ("rise", "fall"):
        for key, pct in (("input", 50), ("output", 50), ("slew_lower", 20), ("slew_upper", 80)):
            lines.append(f"  {key}_threshold_pct_{edge} : {pct};")
    lines += [f"  cell ({name}) {{", f"    area : {area:.6f};"]
    for port, row in pins.items():
        lines += [f"    pin ({port}) {{", f"      direction : {row['direction']};"]
        if port == "clk":
            lines.append("      clock : true;")
        if row["direction"] == "input":
            lines.append(f"      capacitance : {row['input_ff'][corner] / 1000:.9f};")
        lines.append("    }")
    return "\n".join(lines + ["  }", "}", ""])


def lef(name, view, directions):
    def rect(box):
        return "RECT " + " ".join(f"{v / 1000:.3f}" for v in box) + " ;"

    def shapes(rows, pad):
        previous = None
        for layer, *box in rows:
            if previous != layer:
                lines.append(f"{pad}LAYER {layer} ;")
                previous = layer
            lines.append(f"{pad}  {rect(box)}")

    w, h = view["die_nm"]
    lines = ["VERSION 5.8 ;", 'BUSBITCHARS "[]" ;', 'DIVIDERCHAR "/" ;',
             f"MACRO {name}", "  CLASS BLOCK ;", "  ORIGIN 0 0 ;",
             f"  SIZE {w / 1000:.3f} BY {h / 1000:.3f} ;"]
    for port, direction in directions.items():
        pin = view["ports"][port]
        use = "CLOCK" if port == "clk" else "SIGNAL"
        lines += [f"  PIN {port}", f"    DIRECTION {direction.upper()} ;", f"    USE {use} ;", "    PORT"]
        shapes([(pin["layer"], *pin["rect_nm"])], "      ")
        lines += ["    END", f"  END {port}"]
    for net, shapes_nm in view["stripes_nm"].items():
        use = "POWER" if net == "VDD" else "GROUND"
        lines += [f"  PIN {net}", "    DIRECTION INOUT ;", f"    USE {use} ;", "    PORT"]
        shapes(shapes_nm, "      ")
        lines += ["    END", f"  END {net}"]
    lines.append("  OBS")
    for layer, boxes in view["obs_nm"].items():
        shapes([(layer, *box) for box in boxes], "    ")
    return "\n".join(lines + ["  END", f"END {name}", "END LIBRARY", ""])
