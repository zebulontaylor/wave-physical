#!/usr/bin/env python3
"""Check a matched rising source against the previously exported cm3100 tile."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from gate.elastic.prepare import BUILD, CORNERS, clock_to_q, corner, read, digest
from gate.elastic.margins import launch_margins


def control():
    cut = BUILD / "compact_cut15"
    tile = BUILD / "tile_cm3100"
    ref = read(cut / "manifest.json")
    pin = ref["launches"][0]
    table = BUILD.parents[2] / "wave-lab/reports/calibration/tile_cm3100/ocv/table.json"
    periods = {row["tag"]: row["period_ps"] for row in read(table)["entries"]}
    result = dict(layout=tile.name, source_pin=pin, table_sha256=digest(table), corners={})
    for tag in CORNERS:
        sdf = cut / f"{tag}.sdf"
        if digest(sdf) != ref["annotation"][tag]["sdf_sha256"]:
            raise ValueError("unverified source clock-to-Q")
        source = clock_to_q(sdf.read_text())[pin]
        spec = corner(tile, tag, periods[tag], source)
        result["corners"][tag] = dict(
            period_ps=periods[tag], source_cq_fs=source, source_sha256=digest(sdf),
            tile_sha256=spec["annotation"]["sdf_sha256"], capture_fs=spec["capture_fs"],
            matched=launch_margins(spec, "matched", None))
    return result


if __name__ == "__main__":
    print(json.dumps(control(), indent=2))
