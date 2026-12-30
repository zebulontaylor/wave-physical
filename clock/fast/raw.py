"""Prepare a free-running variant of a closed-loop gate trial."""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from closedloop import prepare


def bench(name, design, table):
    """Reuse the original stream, controller and sensor checks around a raw clock."""
    source = prepare.bench(name, design, table)
    start = source.index("    // Keep the bridge running")
    stop = source.index("    always @(posedge fault)", start)
    source = source[:start] + (HERE / "monitor.sv.in").read_text() + source[stop:]
    for old, new in (
        (", pass_clock;", ";"),
        ("    wave_clock_bridge bridge (.tile_clk(raw_clk), .rst, .run, .launch_enable, .drained);", ""),
        ("drive(0);", "drive(0);\n        wait (epoch == 1);"),
        ("            for (int i = 0; i < Words; i++) begin\n                @(posedge launch_clk[j]);",
         "            wait (epoch == 1);\n            for (int i = 0; i < Words; i++) begin\n"
         "                @(posedge launch_clk[j]);"),
        ("wait (ready);\n            for (int i = 0; i < Words + latency;",
         "wait (epoch == 1);\n            for (int i = 0; i < Words + latency;"),
        ("wait (restarting);", "wait (restarting && epoch == 2);"),
        # The final ungated edge can still be travelling down the clock tree
        # at unlock. Reload only after at least one full reference period.
        ("data = stream[0];", "repeat (2) @(negedge ref_clk);\n        "
         "data = stream[0];\n        $fdisplay(cal_log, \"RELOAD %0d\", now_fs());\n        "
         "wait (epoch == 2);"),
        ("wait (&resumed);", "wait (&resumed && reads >= 4);"),
    ):
        if source.count(old) != 1:
            raise ValueError(f"unexpected stream template at {old}")
        source = source.replace(old, new)
    return source + "\n" + (HERE / "bridge_fast_wave.sv").read_text()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate", type=Path)
    parser.add_argument("sensor", type=Path)
    parser.add_argument("table", type=Path)
    parser.add_argument("name")
    args = parser.parse_args()
    out = prepare.prepare(args.gate, args.sensor, args.table, args.name)
    manifest = json.loads((out / "manifest.json").read_text())
    table = json.loads(args.table.read_text())
    tb = out / "gate_tb.sv"
    tb.write_text(bench(args.name, manifest, table))
    manifest["sha256"][tb.name] = prepare.digest(tb)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(out)


if __name__ == "__main__":
    main()
