"""Measure how moving the operand mux edge changes TX timing on the launch probe."""

import json
import re
import sys
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.burst_clock.generator import Trim
from surfing.dot8 import bench
from surfing.readout import registered as reg
from surfing.root_drive import drive
from surfing.tile import trace


def circuit(load):
    d = bench.circuit(bench.PATTERNS["switch"], pilot=True, trim=Trim(select=load))
    # Match the SPARSE launch fixture for both capacitance settings.
    text = d["deck"].replace(".option scale=1u klu", ".option scale=1u sparse")
    return dict(d, deck=re.sub(r"^\.nodeset .*\n", "", text, flags=re.M), select_ff=load)


def measure(d, dest):
    t, s = drive.samples(d, dest)
    words = d["source"]["words"][:2]
    clk = trace.edges(t, s["clk"], 0.9)["rise_ps"]
    select = trace.edges(t, s["select"], 0.9)["rise_ps"]
    if len(clk) != 3 or len(select) != 1 or not clk[0] < select[0] < clk[1]:
        raise ValueError("unexpected clock or select count")
    lead, trail = [], []
    for i, group in enumerate(d["groups"]):
        tx = f"pin_xtx{i}_d"
        en = trace.edges(t, s[f"f{group[0]}"], 0.18)
        if len(en["rise_ps"]) != 2 or len(en["fall_ps"]) != 1:
            raise ValueError(f"unexpected TX pulse count on {i}")
        first, second = en["rise_ps"]
        a, _, end = reg.band(t, s[tx], first, 1.8)
        b, start, _ = reg.band(t, s[tx], second, 1.8)
        if a != words[0] >> i & 1 or b != words[1] >> i & 1 or a == b:
            raise ValueError(f"incorrect switch on {tx}")
        trail.append([round(end - en["fall_ps"][0] - 26, 3), i])
        lead.append([round(second - start - 20, 3), i])
    result = dict(
        select_ff=d["select_ff"],
        select_after_clk_ps=round(select[0] - clk[0], 3),
        rises_ps=clk,
        channels=len(lead),
        tx_lead_slack_ps_bit=min(lead),
        tx_trail_slack_ps_bit=min(trail),
        step_ps=5,
        stop_ps=d["source"]["stop_ps"],
        solver="SPARSE",
        selected_cells=d["selected"],
        spef_sha256=d["annotation"]["spef_sha256"],
        deck_sha256=reg.hd.digest(dest / "run.sp"),
        samples_sha256=trace.payload_sha256(dest / "trace.raw"),
    )
    result["passed"] = min(min(lead), min(trail))[0] >= 0
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--load", type=float, default=14.41)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    d = circuit(args.load)
    if args.simulate:
        reg.simulate(d, args.dest)
    row = measure(d, args.dest)
    print(json.dumps(row, indent=2, allow_nan=False))
    return int(not row["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
