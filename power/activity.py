"""Instrument a wave-gate bench for steady-state pin activity."""

from pathlib import Path
import re


def pins(cells, info):
    names = ["clk"] + [cells[inst][1]["D"] for inst in info["launches"]]
    for inst, (cell, ports) in sorted(cells.items()):
        names.extend(f"{inst}/{p}" for p in sorted(ports))
        # OpenROAD omits open clock dummy outputs from named connections.
        if inst.startswith("clkload") and set(ports) == {"A"}:
            if re.search(r"__\w*inv\w*_\d+$", cell):
                names.append(f"{inst}/Y")
            elif "__clkbuf_" in cell:
                names.append(f"{inst}/X")
            else:
                raise ValueError(f"unknown CTS load {cell}")
    return names


def instrument(bench_text, cells, info):
    names = pins(cells, info)
    probes = "\n".join(f"    assign probes[{i}] = dut.{pin.replace('/', '.')};"
                       for i, pin in enumerate(names))
    report = "\n".join(f'        emit_pin({i}, "{pin}");' for i, pin in enumerate(names))
    block = Path(__file__).with_name("activity.sv.in").read_text()
    block = block.replace("@COUNT@", str(len(names))).replace("@TAPS@", probes)
    check = "if (result[j] !== answers[i-latency][j])"
    done = "wait (&done);"
    result = "wire [M-1:0] result;"
    if any(bench_text.count(token) != 1 for token in ("endmodule", check, done, result)):
        raise ValueError("expected one stream testbench module")
    bench_text = bench_text.replace(result, result + "\n    logic [M-1:0] sampled_q [0:Words-1];")
    bench_text = bench_text.replace(check, "sampled_q[i-latency][j] = result[j];\n                    " + check)
    bench_text = bench_text.replace(done, done + """
        begin
            int q_log;
            q_log = $fopen("power_q.log", "w");
            if (!q_log) $fatal(1, "Cannot open power_q.log");
            for (int i = 0; i < Words; i++) $fdisplay(q_log, "%0d %h", i, sampled_q[i]);
            $fclose(q_log);
        end""")
    return bench_text.replace("endmodule", block.replace("@REPORT@", report) + "endmodule")
