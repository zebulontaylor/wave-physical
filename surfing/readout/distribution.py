"""Estimate the upstream buffer load and pulse distortion from TT Liberty tables."""

from bisect import bisect_left
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import connected, replay


def interpolate(cell, table, slew_ps, load_ff):
    """Interpolate a del_1_7_7 timing table at the specified input slew and output load."""
    body = cell.split(f'{table} ("del_1_7_7") {{', 1)[1].split("}", 1)[0]

    def numbers(key):
        raw = body.split(key + "(", 1)[1].split(");", 1)[0]
        return [float(v) * 1000 for v in re.findall(r"\d+\.\d+", raw)]

    def weights(axis, x):
        if not axis[0] <= x <= axis[-1]:
            raise ValueError("slew or load outside TT table")
        j = max(1, bisect_left(axis, x))
        w = (x - axis[j - 1]) / (axis[j] - axis[j - 1])
        return [(j - 1, 1 - w), (j, w)]

    x, y, z = map(numbers, ("index_1", "index_2", "values"))
    return sum(z[i * len(y) + j] * a * b for i, a in weights(x, slew_ps) for j, b in weights(y, load_ff))


def estimate(directory):
    limits = json.loads((replay.HERE.parent / "sync/limits.json").read_bytes())["tt"]
    lib = (directory / limits["file"]).read_bytes()
    if replay.digest(lib) != limits["sha256"]:
        raise ValueError("use the TT library from sync/limits.json")
    text = lib.decode()

    def cell(name):
        return text.split(f'cell ("sky130_fd_sc_hd__{name}") {{', 1)[1].split("    cell (", 1)[0]

    def cap(name):
        return 1000 * float(re.search(r"\bcapacitance : ([\d.]+)", cell(name))[1])

    driver = cell("clkbuf_16")
    area = float(re.search(r"\barea : ([\d.]+)", driver)[1])
    d = connected.circuit("tail3_w095")
    pins = [
        line.split()[-1]
        for line in d["deck"].splitlines()
        if line.startswith("X") and line.split()[1] == "clk"
    ]
    if pins.count("clkbuf_4") != 20 or pins.count("clkinv_4") != 4 or len(pins) != 24:
        raise ValueError("changed root fanout")
    load = 20 * cap("clkbuf_4") + 4 * cap("clkinv_4")

    def chain(*loads):
        high = d["frontend"]["high_ps"]
        result = dict(load_ff=[round(x, 3) for x in loads])
        for edge in ("rise", "fall"):
            slew = 0.6 * d["frontend"]["clk_ps"]
            delay = 0
            for c in loads:
                delay += interpolate(driver, "cell_" + edge, slew, c)
                slew = interpolate(driver, edge + "_transition", slew, c)
            result[edge] = dict(delay_ps=round(delay, 3), slew_ps=round(slew, 3))
            high += delay if edge == "rise" else -delay
        return dict(result, source_high_ps=round(high, 3))

    return dict(
        single=chain(load),
        four_groups=chain(4 * cap("clkbuf_16"), load / 4),
        four_groups_area_um2=round(5 * area, 4),
        reserve_left_um2=round(connected.price(d)["distribution_reserve_um2"] - 5 * area, 4),
    )


if __name__ == "__main__":
    print(json.dumps(estimate(Path(os.environ["SKY130HD"])), indent=2))
