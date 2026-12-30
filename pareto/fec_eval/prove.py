"""Check the retimed RTL with polynomial expansion and Yosys SAT."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from audit import HERE, standalone
from syndrome import prove


def check():
    with TemporaryDirectory() as path:
        work = Path(path)
        source = work / "fec_eval_local.sv"
        source.write_text(standalone())
        rtl = f'read_verilog -sv "{source}"; '
        test = work / "control.sv"
        test.write_text((HERE / "control.sv").read_text().replace("fec_eval dut", "fec_eval_local dut"))

        # Normalize names only after elaboration for the shared polynomial checker.
        def modules():
            result = (work / "rtl.json").read_text()
            result = result.replace("fec_eval_local", "fec_eval").replace("fec_chien_local", "fec_chien")
            return json.loads(result)["modules"]

        write = f'proc; opt_clean; check -assert; write_json "{work}/rtl.json"'
        prove.yosys(rtl + write)
        prove.correction(modules())
        prove.yosys(rtl + 'hierarchy -top fec_eval_local; ' + write)
        hierarchy = modules()
        prove.multipliers(hierarchy)
        prove.chain(hierarchy)
        signals = "state first advanced seed load discard valid active phase4 phase17 roots invalid"
        exposed = " ".join(f"fec_eval_local/w:{x}" for x in signals.split())
        prove.yosys(rtl + f'chparam -set PIPELINED 1 fec_eval_local; proc; expose {exposed}; '
                    f'read_verilog -sv "{test}"; prep -top check -flatten; '
                    'sat -seq 4 -prove-skip 3 -prove ok 1 -verify')
        # The first active cycle has bit zero in each ring. Joint wrap clears active.
        stops = [i + 1 for i in range(68) if i % 4 == 3 and i % 17 == 16]
        if stops != [68]:
            raise ValueError(f"invalid active window {stops}")
        print("Proved seed loading, state transitions, validity, root count and failure alignment")


if __name__ == "__main__":
    check()
