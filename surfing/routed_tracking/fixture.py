"""Perturb the launch tap without changing the clock spine on a routed dot."""

import re
import sys
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc import dot

HERE = Path(__file__).resolve().parent
SCRATCH = Path("/dev/shm/wavepipe_routed_tracking")
ROUTE = dot.ROUTE.parent / "dot4_tight"
MOVED = (1, 3, 5)
SHIFTS = {"early": -20, "zero": 0, "late": 20}
CASES = ("base", *SHIFTS, "no_boost_early", "no_boost_late")


def nominal(route=ROUTE):
    d = dot.dot_design(route, 640, 70, (), coupled=True)
    if d["annotation"]["profile"] != "tight" or d["annotation"]["generated_masters"] != 387:
        raise ValueError("Expected generated Tight models and wiring for a single dot")
    return d


def launch(deck, shift):
    """Add the shifted minus nominal root voltage at the launch-only tap input."""
    clk = deck.split("Vclk clk 0 ", 1)[1].split("\n\n", 1)[0]
    lines = clk.splitlines()
    if len(lines) != 7:
        raise ValueError("Expected six unrolled clock pulses")
    for j in MOVED:
        row = lines[j + 1].split()
        for i in (1, 3):
            row[i] = f"{float(row[i].removesuffix('p')) + shift}p"
        lines[j + 1] = " ".join(row)
    aux = "Vtarget target 0 " + "\n".join(lines)
    src = "Eperturb injection pin_xb0_0_a target clk 1"
    before = "Xb0_0 pin_xb0_0_a pin_xb0_0_b b0_0 vdd surf_tap_240"
    if deck.count(before) != 1:
        raise ValueError("Launch tap changed")
    return deck.replace(
        before,
        "\n".join((aux, src, ".save v(injection)", before.replace("pin_xb0_0_a", "injection"))),
    )


def cone(g):
    """Return all arithmetic and relay instances driving the least significant sum."""
    needed = {g["outputs"][0]}
    for n in reversed(g["nodes"]):
        if n["id"] in needed:
            needed.update(n["args"])
    return [n for n in g["nodes"] if n["id"] in needed]


def clamp(cell):
    """Ground just the two assist NMOS gates. Keep the PMOS gate on the tap."""
    lines = cell.splitlines()
    kind = lines[0].split()[1]
    lines[0] = lines[0].replace(".subckt " + kind, ".subckt " + kind + "_clamp")
    boost, recharge = [], []
    for i, line in enumerate(lines):
        parts = line.split()
        if not line.startswith("M") or parts[2] != "fast":
            continue
        (rail,) = {parts[1], parts[3]} - {"vdd"}
        if "nfet" in parts[5] and "w=0.8" in parts:
            boost.append(rail)
            parts[2] = "0"
            lines[i] = " ".join(parts)
        elif "pfet" in parts[5] and "w=1.2" in parts:
            recharge.append(rail)
        else:
            raise ValueError(line)
    if sorted(boost) != ["yf", "yt"] or sorted(recharge) != ["gf", "gt"]:
        raise ValueError("Unexpected assist or recharge connections")
    return "\n".join(lines) + "\n"


def disable_boost(d):
    cells = cone(d["graph"])
    original = d["cell_files"]["tight.spice"]
    copies = []
    for kind in sorted({n["op"] for n in cells}):
        (block,) = re.findall(rf"^\.subckt {kind} .*?^\.ends$", original, re.MULTILINE | re.DOTALL)
        copies.append(clamp(block))
    d["cell_files"]["tight.spice"] = original + "".join(copies)
    for n in cells:
        pattern = rf"^Xg{n['id']} .* {n['op']}$"
        (line,) = re.findall(pattern, d["deck"], re.MULTILINE)
        d["deck"] = d["deck"].replace(line + "\n", line + "_clamp\n")


def design(case, route=ROUTE):
    if case not in CASES:
        raise ValueError(case)
    d = nominal(route)
    if case != "base":
        d["deck"] = launch(d["deck"], SHIFTS[case.removeprefix("no_boost_")])
        d["roots"] = ["injection", "pin_xb0_neg0_in"]
    if case.startswith("no_boost_"):
        disable_boost(d)
    d["carry_read_ps"] = 1920
    return d


def simulate(case, scratch=SCRATCH, route=ROUTE):
    dest = scratch / case
    d = design(case, route)
    dot.stage(d, dest)
    dot.simulate(dest)
    return dest


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+", choices=CASES)
    parser.add_argument("--scratch", type=Path, default=SCRATCH)
    args = parser.parse_args()
    for case in args.cases:
        print("Starting", case, flush=True)
        print(simulate(case, args.scratch), flush=True)
