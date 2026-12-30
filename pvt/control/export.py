#!/usr/bin/env python3
"""Export a standalone controller model and per-library SDF for CAE."""

import argparse
import shutil
from tempfile import TemporaryDirectory
from pathlib import Path

from analyze import LIB, MANIFEST, ROOT, TOP, read, sources, verify_route
from gate import models, trial
from screen import check_annotation, digest, dump, run


def controller_model(lib, kinds):
    """Qualify the two select paths of the inverted mux by their data levels."""
    mux = "sky130_fd_sc_hd__mux2i_1"
    tagged, model = models.generate(lib, kinds - {mux})
    if mux not in kinds:
        return tagged, model
    cell, = [m[0] for m in models.CELL.finditer(tagged) if m[1] == mux]
    pins = dict(models.PIN.findall(cell))
    if (list(pins) != ["A0", "A1", "S", "Y"]
            or models._attribute(pins["Y"], "function") != "(!A0&!S) | (!A1&S)"):
        raise ValueError("unexpected inverted mux")
    conditions = {("A0", "negative_unate"): "", ("A1", "negative_unate"): "",
                  ("S", "negative_unate"): "A0 == 1'b0 && A1 == 1'b1",
                  ("S", "positive_unate"): "A0 == 1'b1 && A1 == 1'b0"}
    lines = [f"module {mux}(input A0, A1, S, output Y);",
             "    assign Y = (!A0&!S) | (!A1&S);", "    specify"]

    def qualify(match):
        arc = match[0]
        pin = models._attribute(arc, "related_pin")
        sense = models._attribute(arc, "timing_sense")
        if models._attribute(arc, "timing_type") != "combinational" or "when :" in arc or "sdf_cond :" in arc:
            raise ValueError("unexpected conditional mux arc")
        condition = conditions.pop((pin, sense))
        prefix = f"if ({condition}) " if condition else ""
        lines.append(f"        {prefix}({pin} => Y) = (1, 1);")
        if condition:
            return arc.replace("timing () {", f'timing () {{\n                sdf_cond : "{condition}";')
        return arc

    updated = models.ARC.sub(qualify, cell)
    if conditions:
        raise ValueError("missing mux timing path")
    return tagged.replace(cell, updated), model + "\n".join(lines + ["    endspecify", "endmodule", ""])


def export(base):
    source = base / "route" / TOP
    info = verify_route(base, TOP)
    hashes = read(base / "inputs.json")
    if any(hashes[p.name] != digest(p) for p in sources(base)):
        raise ValueError("stale controller RTL")
    # The mapping and PVT libraries have the same TT filename but
    # different file contents. Keep both fingerprints.
    mapping_lib, = [hashes.pop(name) for name in list(hashes) if name.endswith(".lib")]
    if mapping_lib != info["proof"]["cells_sha256"]:
        raise ValueError("route proof used another cell library")
    cells = trial.inventory((source / "routed.v").read_text())
    outputs = ["probe", *(f"clk_code[{i}]" for i in range(4)), "clk_req", "run", "fault"]
    captures = [k for k, (_, pins) in cells.items() if pins.get("Q") in outputs]
    taps = {pins["D"]: k for k, (_, pins) in cells.items() if pins.get("D", "").startswith("taps[")}
    if len(captures) != len(outputs) or len(taps) != 4:
        raise ValueError("controller I/O register inventory changed")
    gate = base / "gate"
    gate.mkdir(exist_ok=True)
    (gate / "manifest.json").unlink(missing_ok=True)
    hashes.update(info["sha256"], **{"mapped.v": info["proof"]["base_sha256"]})
    annotations = {}
    common = None
    for corner, spec in read(MANIFEST)["corners"].items():
        lib = LIB / spec["file"]
        hashes[lib.name] = digest(lib)
        if hashes[lib.name] != spec["sha256"]:
            raise ValueError(f"changed Liberty file {lib}")
        tagged, model = controller_model(lib, {kind for kind, _ in cells.values()})
        if common and model != common:
            raise ValueError(f"{corner}: inconsistent cell models")
        common = model
        work = base / "export" / corner
        work.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=work) as tmp:
            copy = Path(tmp) / lib.name
            copy.write_text(tagged)
            for folder, library in ((work, lib), (work / "tagged", copy)):
                folder.mkdir(exist_ok=True)
                run(["sta", "-threads", "1", "-no_init", "-exit", str(Path(__file__).with_name("export.tcl").resolve())],
                    folder, "sta.log", TOP=TOP, NETLIST=str(source / "routed.v"),
                    LIB=str(library), PARASITICS=str(source / "routed.spef"),
                    INTERNAL="0", WAVE_CLOCK_PORT="ref_clk")
                check_annotation(folder / "parasitics.rpt")
                if "Warning:" in (folder / "sta.log").read_text():
                    raise ValueError(f"inspect STA warnings in {folder}")
        if (work / "paths.tsv").read_bytes() != (work / "tagged/paths.tsv").read_bytes():
            raise ValueError("condition tagging changed controller timing")
        raw = work / "tagged/raw.sdf"
        sdf, coverage = trial.delays(raw.read_text(), cells, captures, model)
        path = gate / (corner + ".sdf")
        path.write_text(sdf)
        coverage.update(sdf_sha256=digest(path), raw_sdf_sha256=digest(raw))
        annotations[corner] = coverage
        print(corner, coverage["cell_arcs"], "cell arcs", flush=True)
    (gate / "cells.v").write_text(common)
    shutil.copyfile(source / "routed.v", gate / "routed.v")
    dump(gate / "manifest.json", dict(top=TOP, route=str(source.relative_to(ROOT)),
         annotation=annotations, captures=captures, tap_registers=taps, source_sha256=hashes,
         mapping_lib_sha256=mapping_lib,
         sha256={p: digest(gate / p) for p in ("routed.v", "cells.v")}))
    print(gate)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    args = parser.parse_args()
    export(args.build.resolve())
