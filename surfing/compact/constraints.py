"""Read the active-low latch constraints from the same TT Liberty as the DFF."""

from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.sync.limits import bound

HERE = Path(__file__).resolve().parent


def extract():
    ref = json.loads((HERE.parent / "sync/limits.json").read_text())["tt"]
    raw = (Path(os.environ["SKY130HD"]) / ref["file"]).read_bytes()
    if sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("wrong TT process library")
    body = raw.decode().split('cell ("sky130_fd_sc_hd__dlxtn_1") {')[1].split('pin ("Q")')[0]
    if 'enable : "!GATE_N"' not in body or 'data_in : "D"' not in body:
        raise ValueError("expected transparent-low latch")
    specs = {}
    for arc in body.split("timing () {")[1:]:
        kind = re.search(r'timing_type : "([^"]+)"', arc)[1]
        curves = dict(re.findall(r'(fall|rise)_constraint \("[^"]+"\) \{([^}]+)\}', arc))
        if kind in specs or 'related_pin : "GATE_N"' not in arc:
            raise ValueError("changed timing model")
        specs[kind] = curves
    if (set(specs) != {"min_pulse_width","setup_rising","hold_rising"} or
            set(specs["min_pulse_width"]) != {"fall"}):
        raise ValueError("unexpected latch constraints")
    result = dict(file=ref["file"], sha256=ref["sha256"],
                  cell="dlxtn_1", area_um2=float(re.search(r"area : ([\d.]+)", body)[1]),
                  min_slew_ps=10, max_data_ps=50, max_rise_ps=55)
    for kind in ("setup_rising", "hold_rising"):
        if set(specs[kind]) != {"fall", "rise"}:
            raise ValueError("missing data edge")
        result[kind] = ceil(max(0, *(bound(v, 50, 55) for v in specs[kind].values())))
    result["min_low"] = {str(limit):ceil(bound(specs["min_pulse_width"]["fall"], None, limit))
                         for limit in (31, 33, 43, 45, 55)}
    return result


if __name__ == "__main__":
    print(json.dumps(extract(), indent=2))
