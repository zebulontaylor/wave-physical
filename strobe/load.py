"""Repeat the strobe STA at a different output load without changing the route."""

import argparse
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from strobe.build import HERE, PREFIX, check_annotation, digest, read_codes, run
from strobe.check import check


def sweep(work, load_ff):
    report = json.loads((work / "results.json").read_text())
    check(report)
    pdk = Path(os.environ["SKY130HD"]).resolve()
    inputs = [work / "routed.v", work / "routed.spef", HERE / "sink.v", HERE / "measure.tcl"]
    libs = {tag: pdk / f"{PREFIX}{corner['library']}.lib" for tag, corner in report["corners"].items()}
    for path in [*inputs, *libs.values()]:
        if digest(path) != report["sha256"][path.name]:
            raise ValueError(f"changed {path}")
    result = {}
    with TemporaryDirectory(dir=work) as tmp:
        scratch = Path(tmp)
        for path in inputs[:2]:
            shutil.copyfile(path, scratch / path.name)
        # Reuse the same case analysis and receiver checks at the new load.
        script = (HERE / "measure.tcl").read_text()
        original = "set_load 0.010 [all_outputs]"
        if script.count(original) != 1:
            raise ValueError("expected one nominal output load")
        (scratch / "measure.tcl").write_text(script.replace(original, f"set_load {load_ff / 1000} [all_outputs]"))
        for tag, lib in libs.items():
            run(["sta", "-no_init", "-exit", "measure.tcl"], scratch, f"{tag}.log",
                LIB=str(lib), TAG=tag, SINK=str(HERE / "sink.v"))
            check_annotation(scratch / "parasitics.rpt")
            if ("Warning:" in (scratch / f"{tag}.log").read_text() or
                    (scratch / "limits.rpt").read_text().strip()):
                raise ValueError(f"{tag}: STA warnings or electrical violations at {load_ff} fF")
            result[tag] = read_codes(scratch, tag)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("load_ff", type=int)
    args = parser.parse_args()
    if args.load_ff <= 0:
        parser.error("expected a positive load in fF")
    for tag, rows in sweep(args.work, args.load_ff).items():
        print(tag, "phase (ps)", *(row["phase_ps"] for row in rows))
        print("  launch rise (ps)", rows[0]["launch_rise_ps"],
              "capture rise (ps)", rows[0]["capture_rise_ps"], "to", rows[-1]["capture_rise_ps"])
        print("  max slew (ps)", max(v for row in rows for k, v in row.items() if k.endswith("_slew_ps")),
              "minimum half-period (ps)", max(max(row["min_low_ps"], row["min_high_ps"]) for row in rows))


if __name__ == "__main__":
    main()
