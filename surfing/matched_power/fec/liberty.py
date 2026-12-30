"""Extract the added clock pin loads and dfxtp_4 constraints from pinned TT HD."""

import json
from pathlib import Path
import re

from surfing.reference import hd
from surfing.registered_pvt import limits

FILE = Path(__file__).with_name("liberty.json")


def extract(directory):
    source = limits.SOURCES["tt"]
    path = directory/source["file"]
    if hd.digest(path) != source["sha256"]:
        raise ValueError("different TT HD Liberty")
    text = path.read_text()
    rows = {}
    for kind in ("inv_6", "clkinvlp_4", "inv_8", "bufinv_16", "clkinv_1", "dfxtp_4"):
        cell = text.split(f'cell ("{hd.PREFIX}{kind}") {{', 1)[1].split("    cell (", 1)[0]
        pin = "CLK" if kind == "dfxtp_4" else "A"
        block = cell.split(f'pin ("{pin}") {{', 1)[1].split("}", 1)[0]
        rows[kind] = dict(pin_ff=round(1000*float(re.search(r"\bcapacitance : ([\d.]+)", block)[1]), 3),
                          slew_ps=round(1000*min(map(float, re.findall(r"max_transition : ([\d.]+)", cell))), 3))
    tables = {}
    for arc in cell.split('pin ("Q")', 1)[0].split("timing () {")[1:]:
        key = re.search(r'timing_type : "([^"]+)"', arc)[1]
        if 'related_pin : "CLK"' not in arc or key in tables:
            raise ValueError("wrong launch timing")
        template = "constraint_3_0_1" if key == "min_pulse_width" else "vio_3_3_1"
        tables[key] = {edge: " ".join(v.replace(chr(92), "").split())
                       for edge, name, v in re.findall(r'(rise|fall)_constraint \("([^"]+)"\) \{([^}]+)\}', arc)
                       if name == template}
    if set(tables) != set(limits.tables("tt")["dfxtp_1"]) or any(len(v) != 2 for v in tables.values()):
        raise ValueError("incomplete launch constraints")
    return dict(sha256=source["sha256"], cells=rows, dfxtp_4=tables)


if __name__ == "__main__":
    import os
    print(json.dumps(extract(Path(os.environ["SKY130HD"])), indent=2))
