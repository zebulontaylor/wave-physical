"""Sum MAXIMUM SDF delays on the selected paths for a fixed code."""

import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re

from strobe.check import PORTS, check


def delays(text):
    if "(TIMESCALE 1ns)" not in text:
        raise ValueError("expected nanosecond SDF")
    wires, arcs = {}, {}
    for block in text.split(" (CELL\n")[1:]:
        inst = re.search(r"\(INSTANCE *(\w*)\)", block)[1]
        for kind, start, end, rise, fall in re.findall(
                r"^    \((INTERCONNECT|IOPATH) (\S+) (\S+) \(([^)]+)\) \(([^)]+)\)", block, re.M):
            pair = tuple(int(Decimal(value.split(":")[2]) * 1_000_000) for value in (rise, fall))
            if kind == "INTERCONNECT":
                wires[end] = start, pair
            else:
                arcs[inst, start, end] = pair
    return wires, arcs


def path(wires, arcs, code, port):
    """Follow the selected mux inputs from the output back to clk."""
    pin = port + "_clk"
    steps = []
    while pin != "clk":
        pin, pair = wires[pin]
        steps.append((pair, False))
        if pin == "clk":
            break
        inst, output = pin.split("/")
        data = "A"
        if inst + "/S" in wires:
            select = wires[inst + "/S"][0]
            bit = int(re.fullmatch(r"code\[([012])\]", select)[1])
            data += str((code >> bit) & 1)
        steps.append((arcs[inst, data, output], output == "Y"))
        pin = f"{inst}/{data}"
    return reversed(steps)


def edges(wires, arcs, row):
    """Track each source edge through inversions and bound inertial cancellation."""
    result = dict(code=row["code"], min_high_fs=0, min_low_fs=0)
    for port in PORTS:
        rise = fall = 0
        inverted = False
        for pair, invert in path(wires, arcs, row["code"], port):
            inverted ^= invert
            dr, df = reversed(pair) if inverted else pair
            # Each new input edge must arrive after the prior output edge.
            result["min_high_fs"] = max(result["min_high_fs"], rise + dr - fall + 1)
            result["min_low_fs"] = max(result["min_low_fs"], fall + df - rise + 1)
            rise += dr
            fall += df
        if inverted:
            raise ValueError(f"{port} clock inverted")
        result[f"{port}_rise_fs"] = rise
        result[f"{port}_fall_fs"] = fall
        result["min_high_fs"] = max(result["min_high_fs"], 1000 * row[f"{port}_min_high_ps"] + rise - fall)
        result["min_low_fs"] = max(result["min_low_fs"], 1000 * row[f"{port}_min_low_ps"] + fall - rise)
    result["phase_fs"] = result["capture_rise_fs"] - result["launch_rise_fs"]
    return result


def arrivals(work, report):
    check(report)
    corners = {}
    for tag, corner in report["corners"].items():
        sdf = Path(work) / f"{tag}.sdf"
        if hashlib.sha256(sdf.read_bytes()).hexdigest() != report["sha256"][sdf.name]:
            raise ValueError(f"changed {sdf}")
        wires, arcs = delays(sdf.read_text())
        rows = [edges(wires, arcs, row) for row in corner["codes"]]
        corners[tag] = dict(codes=rows)
    return dict(corners=corners)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    work = parser.parse_args().work
    result = arrivals(work, json.loads((work / "results.json").read_text()))
    path = work / "sdf.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    print(path)


if __name__ == "__main__":
    main()
