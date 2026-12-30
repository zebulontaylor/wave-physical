"""Bound TT dfxtp_1 constraints through the second data slew interval."""

import json
from math import ceil
import re

from surfing.readout import liberty
from surfing.sync.limits import bound


def data_bound(table, data, clock):
    """Take the maximum over both pieces, including the 500 ps breakpoint."""
    if data <= 500:
        return bound(table, data, clock)

    def values(field):
        row = re.search(rf"{field}\((.*?)\);", table)[1]
        return [1000*float(x) for x in re.findall(r"-?\d+\.\d+", row)]

    if (values("index_1") != [10, 500, 1500] or values("index_2") != [10, 500, 1500]
            or data > 1500 or not 10 <= clock <= 500):
        raise ValueError("outside supported TT slew intervals")
    # Each rectangle is bilinear. Its extrema are at the corners.
    first = bound(table, 500, clock)
    v = values("values")
    ends = [v[k] + (data-500)/1000*(v[k+1]-v[k]) for k in (1, 4)]
    return max(first, ends[0], ends[0] + (clock-10)/490*(ends[1]-ends[0]))


def timing(measured, bank):
    if bank != "result":
        raise ValueError("pipe6 expects dfxtp_1 throughout")
    data = liberty.ceiling(measured["data_slew"])
    clock = liberty.ceiling(measured["clock_slew"])
    limits = liberty.capture([10, min(500, data)], [10, clock])
    if data > 500:
        tables = json.loads((liberty.HERE/"registered-limits.json").read_bytes())["dfxtp_1"]
        limits["data_slew"] = data
        for key, guard in (("setup", 44), ("hold", 38)):
            arcs = tables[key+"_rising"].values()
            limits[key] = guard + ceil(max(0, *(data_bound(v, data, clock) for v in arcs)))
    return dict(measured_ps=measured, budget_ps=limits,
                margin_ps={k: round(measured[k][0]-limits[k], 3)
                           for k in ("setup", "hold", "high", "low")})
