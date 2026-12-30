"""Attach the same RF write gates and loads as the PC-only transistor bench."""

import importlib.util
import json
from pathlib import Path

from surfing.pc_clock import ORDER, WINDOWS, source
from surfing.tile import trace

HERE = Path(__file__).resolve().parent
PHY = HERE.parents[2] / "wave-rv32/surfing/pc_only/physical/bench.py"
spec = importlib.util.spec_from_file_location("pc_rf", PHY)
rf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rf)
START = 500


def loads(caps):
    return [
        *[f"C{name} {name} 0 6f" for name in WINDOWS if name != "write_window"],
        "Cwindow write_window 0 2f",
        "Xlocal vdd write_window 0 0 vdd vdd local and2_1",
        "Clocal local 0 2f",
        "Xwen local 0 0 vdd vdd wen buf_8",
        f"Cwen wen 0 {30 * caps['root'] + 8:g}f",
        "Xprecommit 0 local 0 0 vdd vdd precommit nor2b_1",
        "Cprecommit precommit 0 2f",
        "Xcg precommit 0 0 vdd vdd cg buf_8",
        f"Ccg cg 0 {32 * caps['commit'] + 8:g}f",
        "Xsel wen vdd 0 0 vdd vdd sel and2_1",
        "Csel sel 0 2f",
        "Xg sel 0 0 vdd vdd g buf_8",
        f"Cg g 0 {32 * caps['row'] + 8:g}f",
    ]


def fixture(corner, trim, caps, period=40000, slots=1, step=15):
    _, v, temp = rf.CORNERS[corner]
    stop = START + period * slots
    save = [
        "clk",
        *WINDOWS,
        "local",
        "cg",
        "g",
        "timing_amps",
        f"pt{len(trim) - 1}_{len(trim[-1]) - 1}",
    ]
    lines = [
        "SKY130 PC strobe timing",
        ".option scale=1u klu",
        f".temp {temp}",
        ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
        '.include "../models.spice"',
        '.include "../hd.spice"',
        '.include "../extra.spice"',
        f"Vdd vdd 0 {v}",
        f"Vclk clk 0 pulse(0 {v} {START - 50}p 100p 100p {period / 2 - 100:g}p {period}p {slots})",
        *source(trim),
        *loads(caps),
        ".save " + " ".join(f"v({pin})" for pin in save) + " i(vdd)",
        ".control",
        "set num_threads=1",
        ".endc",
        f".tran {step}p {stop}p 0 {step}p",
        ".end",
        "",
    ]
    return "\n".join(lines), stop


def endpoints(t, s, v):
    edges = {name: trace.edges(t, s[name], v * 0.5) for name in WINDOWS}
    return [round(edges[name][("rise_ps", "fall_ps")[edge]][0] - START, 3) for _, name, edge in ORDER]


def windows(t, s, v):
    """Return scalar 50% edge times from the CPU edge and 20–80% slews."""
    records = {}
    for pin in WINDOWS:
        low, mid, high = (trace.edges(t, s[pin], q * v) for q in (0.2, 0.5, 0.8))
        records[pin] = {
            "rise_ps": round(mid["rise_ps"][0] - START, 3),
            "fall_ps": round(mid["fall_ps"][0] - START, 3),
            "rise_slew_ps": round(high["rise_ps"][0] - low["rise_ps"][0], 3),
            "fall_slew_ps": round(low["fall_ps"][0] - high["fall_ps"][0], 3),
        }
    return records


def export(path, t, s, v):
    """Export original voltage samples using the rising PC edge as time zero."""
    (path / "windows.json").write_text(json.dumps(windows(t, s, v), indent=2) + "\n")
    with (path / "write.tsv").open("w") as fp:
        fp.write("ps\treturn_word\twrite_window\n")
        for stamp, a, b in zip(t, s["return_word"], s["write_window"], strict=True):
            fp.write(f"{stamp - START}\t{a}\t{b}\n")
