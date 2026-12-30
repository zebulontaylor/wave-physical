"""Run in KLayout to compare the additional Forney HD models with HD GDS."""

from hashlib import sha256
import json
import os
from pathlib import Path

import pya


def cells(path):
    result = {}
    for file in sorted(path.glob("sky130_fd_sc_hd__*.gds")):
        layout = pya.Layout()
        layout.read(str(file))
        top = layout.top_cell()
        if top.name != file.stem or layout.dbu != .001:
            raise ValueError(f"unexpected units or name in {file}")

        def layer(index):
            return pya.Region(top.begin_shapes_rec(layout.layer(index, 20)))

        gates, well = layer(65) & layer(66), layer(64)
        row = dict(spice=sha256(file.with_suffix(".spice").read_bytes()).hexdigest(),
                   gds=sha256(file.read_bytes()).hexdigest())
        for kind, region in (("n", gates-well), ("p", gates & well)):
            if any(not poly.is_box() for poly in region.each()):
                raise ValueError("expected rectangular gates")
            widths = [poly.bbox().height() for poly in region.each()]
            row[kind] = dict(fingers=len(widths), width_nm=sum(widths), max_width_nm=max(widths),
                             lengths_nm=sorted({poly.bbox().width() for poly in region.each()}))
        result[file.stem.split("__")[1]] = row
    return result


directory = Path(os.environ["FEC_HD"])
(directory/"geometry.json").write_text(json.dumps(cells(directory), indent=2)+"\n")
