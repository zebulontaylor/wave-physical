"""Bind a launch-bank strength change to the mapped quadratic cube."""

from pathlib import Path
from hashlib import sha256
import json

HERE = Path(__file__).resolve().parent
TOP = "fec_pow3_pipe"


def plan(folder):
    module = json.loads((folder/"mapped.json").read_text())["modules"][TOP]
    primary = set(module["ports"]["data"]["bits"])
    pins = {}
    for name,gate in module["cells"].items():
        if gate["type"] == "sky130_fd_sc_hd__dfxtp_1":
            bit, = gate["connections"]["D"]
            if bit in primary:
                if bit in pins:
                    raise ValueError("duplicate input register")
                pins[bit] = name
    if len(primary) != 10 or pins.keys() != primary:
        raise ValueError("wrong launch bank")
    return dict(top=TOP, mapped_sha256=sha256((folder/"mapped.v").read_bytes()).hexdigest(),
                edits=[dict(instance=pins[bit],resize="sky130_fd_sc_hd__dfxtp_4") for bit in sorted(pins)])


if __name__ == "__main__":
    data = plan(HERE.parents[1]/"build/pareto/fec/pow3_g2")
    (HERE/"drive.json").write_text(json.dumps(data,indent=2)+"\n")
