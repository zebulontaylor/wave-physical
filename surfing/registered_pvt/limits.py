"""Bound both data polarities and every characterized clock phase at measured pin slews."""

import hashlib
import json
import math
from pathlib import Path
import re

from surfing.readout.liberty import ceiling
from surfing.sync.limits import bound

HERE = Path(__file__).resolve().parent
SOURCES = json.loads((HERE.parent / "sync/limits.json").read_bytes())
CELLS = {"dlxtn_1": "GATE_N", "dfxtp_1": "CLK"}


def extract(directory, corner):
    ref = SOURCES[corner]
    path = directory / ref["file"]
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError(f"expected pinned {corner} Liberty")
    text = raw.decode()
    if 'time_unit : "1ns"' not in text or 'capacitive_load_unit(1.0000000000, "pf")' not in text:
        raise ValueError("unexpected Liberty units")
    for name, axes in (("vio_3_3_1", ["related_pin_transition", "constrained_pin_transition"]),
                       ("constraint_3_0_1", ["related_pin_transition"])):
        template = text.split(f'lu_table_template ("{name}") {{', 1)[1].split("}", 1)[0]
        if re.findall(r'variable_\d+ : "([^"]+)"', template) != axes:
            raise ValueError("unexpected Liberty axes")
    for edge in ("rise", "fall"):
        for name, value in (("input", 50), ("slew_lower", 20), ("slew_upper", 80)):
            key = f"{name}_threshold_pct_{edge}"
            if float(re.search(rf"{key}\s*:\s*([\d.]+)", text)[1]) != value:
                raise ValueError(f"wrong {key}")

    def load(cell):
        pin = text.split(f'cell ("sky130_fd_sc_hd__{cell}") {{', 1)[1].split('pin ("A")', 1)[1]
        return round(1000 * float(re.search(r'\s+capacitance : ([^;]+)', pin)[1]), 5)

    result = dict(file=path.name, sha256=ref["sha256"], buffer_pin_ff=load("clkbuf_4"),
                  spare_pin_ff=load("clkinv_2"))
    for cell, pin in CELLS.items():
        body = text.split(f'cell ("sky130_fd_sc_hd__{cell}") {{', 1)[1].split('pin ("Q")', 1)[0]
        entries = result[cell] = {}
        for arc in body.split("timing () {")[1:]:
            kind = re.search(r'timing_type : "([^"]+)"', arc)[1]
            if kind in entries or f'related_pin : "{pin}"' not in arc:
                raise ValueError("unexpected timing arc")
            tables = entries[kind] = {}
            template = "constraint_3_0_1" if kind == "min_pulse_width" else "vio_3_3_1"
            for edge, name, table in re.findall(r'(fall|rise)_constraint \("([^"]+)"\) \{([^}]+)\}', arc):
                if edge in tables or name != template:
                    raise ValueError("unexpected constraint")
                tables[edge] = " ".join(table.replace(chr(92), "").split())
    validate(result, corner)
    return result


def validate(tables, corner):
    ref = SOURCES[corner]
    if tables["file"] != ref["file"] or tables["sha256"] != ref["sha256"]:
        raise ValueError("wrong constraint corner")
    data = {"fall", "rise"}
    for cell in CELLS:
        widths = {"fall"} if cell == "dlxtn_1" else data
        expected = dict(setup_rising=data, hold_rising=data, min_pulse_width=widths)
        if {k: set(v) for k, v in tables[cell].items()} != expected:
            raise ValueError("incomplete sequential constraints")


def tables(corner):
    result = json.loads((HERE / "tables.json").read_bytes())[corner]
    validate(result, corner)
    return result


def pulse(cell, edge, slope, period):
    guard = 20 + math.ceil(5 + period / 2000)
    return math.ceil(bound(cell["min_pulse_width"][edge], None, ceiling(slope))) + guard


def widths(cell, rise, fall, period):
    limits = dict(low=pulse(cell, "fall", fall, period))
    if "rise" in cell["min_pulse_width"]:
        limits["high"] = pulse(cell, "rise", rise, period)
    return limits


def setup_hold(cell, data, clock):
    def worst(kind):
        return math.ceil(max(0, *(bound(t, ceiling(data), ceiling(clock))
                                   for t in cell[kind].values())))
    return worst("setup_rising"), worst("hold_rising")


def launch(corner, measured, period):
    cell = tables(corner)["dlxtn_1"]
    rise, fall = measured["rise_slew"], measured["fall_slew"]
    setup, hold = setup_hold(cell, measured["data_slew"], rise)
    guard = 20 + math.ceil(5 + period / 1000)
    budget = dict(**widths(cell, rise, fall, period), ext_pre=setup + guard, ext_post=hold + guard,
                  tx_pre=20, tx_post=guard)
    slack = {key: round(measured[key][0] - limit, 3) for key, limit in budget.items()}
    return dict(budget_ps=budget, slack_ps=slack, passed=min(slack.values()) >= 0)


def capture(corner, data, clock, period, cycles=3):
    cell = tables(corner)["dfxtp_1"]
    setup, hold = setup_hold(cell, data, clock)
    interval = math.ceil(5 + period / 1000)
    return dict(data_slew=ceiling(data), clock_slew=ceiling(clock),
                setup=setup + 20 + (cycles + 1) * interval, hold=hold + 20 + cycles * interval,
                **widths(cell, clock, clock, period))


if __name__ == "__main__":
    import os
    directory = Path(os.environ["SKY130HD"])
    print(json.dumps({c: extract(directory, c) for c in ("tt", "ff", "ss")}, indent=2))
