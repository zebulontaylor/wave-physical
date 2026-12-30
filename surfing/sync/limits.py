"""Bound the HD dfxtp_1 constraints for the measured synchronous waveforms."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re


LIB = {"tt": "tt_025C_1v80", "ff": "ff_n40C_1v95", "ss": "ss_n40C_1v40"}


def bound(text, data, maximum_clk):
    """Interpolate the first table rectangle. Times are in ps."""
    def numbers(field):
        row = re.search(rf'{field}\((.*?)\);', text, re.S)[1]
        return [1000*float(x) for x in re.findall(r'-?\d+\.\d+', row)]

    def blend(x, limits, a, b):
        if not limits[0] <= x <= limits[1]:
            raise ValueError("slew outside first Liberty interval")
        return a + (b-a)*(x-limits[0])/(limits[1]-limits[0])

    clock = numbers("index_1")
    vals = numbers("values")
    if data is None:
        return max(blend(t, clock, vals[0], vals[1]) for t in (10, maximum_clk))
    slew = numbers("index_2")
    def evaluate(t, s):
        values = [blend(s, slew, vals[k], vals[k+1]) for k in (0, len(slew))]
        return blend(t, clock, *values)
    return max(evaluate(t, s) for t in (10, maximum_clk) for s in (10, data))


def extract(corner, directory, maximum_clk):
    lib = directory / f"sky130_fd_sc_hd__{LIB[corner]}.lib"
    raw = lib.read_bytes()
    text = raw.decode()
    template = text.split('lu_table_template ("vio_3_3_1") {', 1)[1].split("}", 1)[0]
    if (re.findall(r'variable_\d+ : "([^"]+)"', template) !=
            ["related_pin_transition", "constrained_pin_transition"] or
            'time_unit : "1ns"' not in text):
        raise ValueError("unexpected Liberty conventions")
    for edge in ("rise", "fall"):
        for kind, expected in (("slew_lower", 20), ("slew_upper", 80), ("input", 50)):
            if float(re.search(rf"{kind}_threshold_pct_{edge}\s*:\s*([\d.]+)", text)[1]) != expected:
                raise ValueError("unexpected threshold")
    width = text.split('lu_table_template ("constraint_3_0_1") {', 1)[1].split("}", 1)[0]
    if 'variable_1 : "related_pin_transition"' not in width:
        raise ValueError("unexpected pulse-width argument")
    body = text.split('cell ("sky130_fd_sc_hd__dfxtp_1") {', 1)[1].split('pin ("Q")', 1)[0]
    data = 250 if corner == "ss" else 80
    limits = {}
    for section in body.split("timing () {")[1:]:
        kind = re.search(r'timing_type : "([^"]+)"', section)[1]
        tables = dict(re.findall(r'(fall|rise)_constraint \("[^"]+"\) \{([^}]+)\}', section))
        if kind in limits or len(tables) != 2 or 'related_pin : "CLK"' not in section:
            raise ValueError("unexpected constraint")
        if kind == "min_pulse_width":
            # OpenSTA uses the pulse's leading edge to select the constraint.
            limits["min_high"] = math.ceil(bound(tables["rise"], None, maximum_clk))
            limits["min_low"] = math.ceil(bound(tables["fall"], None, maximum_clk))
        else:
            limits[kind] = math.ceil(max(0, *(bound(table, data, maximum_clk)
                                              for table in tables.values())))
    if set(limits) != {"min_high", "min_low", "setup_rising", "hold_rising"}:
        raise ValueError("unexpected timing checks")
    return dict(sha256=sha256(raw).hexdigest(), file=lib.name,
                max_data_slew_ps=data, max_clock_slew_ps=maximum_clk, min_slew_ps=10, **limits)


if __name__ == "__main__":
    directory = Path(os.environ["SKY130HD"])
    limits = {c:extract(c, directory, 20) for c in LIB}
    for corner, slew in {"tt": 180, "ff": 130, "ss": 650}.items():
        limits[corner+"_tree"] = extract(corner, directory, slew)
    print(json.dumps(limits, indent=2))
