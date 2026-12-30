"""Bound the TT register constraints at measured pin slews within the first table rectangle."""

from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.sync.limits import bound

HERE = Path(__file__).resolve().parent


def extract(library):
    ref = json.loads((HERE / "routed-limits.json").read_bytes())
    raw = (library / ref["file"]).read_bytes()
    if sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("expected pinned TT Liberty")
    lib = raw.decode()
    result = dict(file=ref["file"], sha256=ref["sha256"])
    for cell, pin in (("dlxtn_1", "GATE_N"), ("dfxtp_1", "CLK")):
        body = lib.split(f'cell ("sky130_fd_sc_hd__{cell}") {{', 1)[1].split('pin ("Q")', 1)[0]
        entries = result[cell] = {}
        for arc in body.split("timing () {")[1:]:
            kind = re.search(r'timing_type : "([^"]+)"', arc)[1]
            if kind in entries or f'related_pin : "{pin}"' not in arc:
                raise ValueError("unexpected sequential arc")
            tables = entries[kind] = {}
            for edge, table in re.findall(r'(fall|rise)_constraint \("[^"]+"\) \{([^}]+)\}', arc):
                tables[edge] = " ".join(table.replace(chr(92), "").split())
        if set(entries) != {"setup_rising", "hold_rising", "min_pulse_width"}:
            raise ValueError("unexpected sequential constraints")
    return result


def ceiling(value):
    if value[0] < 10 or value[1] < value[0]:
        raise ValueError("slew outside Liberty range")
    return 5 * math.ceil(value[1] / 5)


def constraints(cell, data, rise, fall):
    tables = json.loads((HERE / "registered-limits.json").read_bytes())[cell]

    def worst(kind):
        return math.ceil(max(0, *(bound(v, data, rise) for v in tables[kind].values())))

    width = tables["min_pulse_width"]
    result = dict(
        setup=worst("setup_rising"),
        hold=worst("hold_rising"),
        low=math.ceil(bound(width["fall"], None, fall)),
    )
    if "rise" in width:
        result["high"] = math.ceil(bound(width["rise"], None, rise))
    return result


def capture(data_slew, clock_slew):
    d, c = ceiling(data_slew), ceiling(clock_slew)
    limits = constraints("dfxtp_1", d, c, c)
    return dict(
        data_slew=d,
        clock_slew=c,
        setup=limits["setup"] + 44,
        hold=limits["hold"] + 38,
        high=limits["high"] + 26,
        low=limits["low"] + 26,
    )


def launch(measured):
    data, rise, fall = (ceiling(measured[k]) for k in ("data_slew", "rise_slew", "fall_slew"))
    limits = constraints("dlxtn_1", data, rise, fall)
    budget = dict(
        low=limits["low"] + 26,
        ext_pre=limits["setup"] + 26,
        ext_post=limits["hold"] + 26,
        tx_pre=20,
        tx_post=26,
    )
    slack = {k: round(measured[k][0] - v, 3) for k, v in budget.items()}
    return dict(budget_ps=budget, slack_ps=slack, passed=min(slack.values()) >= 0)


if __name__ == "__main__":
    import os

    print(json.dumps(extract(Path(os.environ["SKY130HD"])), indent=2))
