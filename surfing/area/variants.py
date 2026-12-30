"""Compare the scheduled, shared-transmitter and three-input parity graphs."""

from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.area.estimate import DUAL, HERE, PHYSICAL, SURF, digest, estimate, footprints
from surfing.optimized.run import circuit


def compare(name, variant, controls, layout, **options):
    candidate = circuit(name, variant, **options)
    row = estimate(name, controls, layout, variant, candidate)
    graph = json.dumps(candidate["graph"], separators=(",", ":")) + "\n"
    cells = row["by_group"]
    if any(not g["measured_footprint"] for g in cells.values()):
        raise ValueError(f"Missing drawn cell in {name} {variant}")
    data = sum(g["area_um2"] for g in cells.values() if g["cell"] in DUAL | {"sxor3"})
    return dict(graph_sha256=sha256(graph.encode()).hexdigest(),
                source_sha256=row["source_sha256"], levels=row["levels"],
                counts={k:v["instances"] for k,v in cells.items()},
                input_bits=row["input_bits"], data_rails=row["data_rails"],
                data_gates=row["data_gates"], data_layout_um2=round(data, 6),
                transistor_count=row["transistor_count"], gate_width_um=row["gate_width_um"],
                pads=row["pads"], deck_um2=row["deck_um2"], prefill_um2=row["prefill_um2"],
                vs_reference_x=row["vs_reference_x"])


def report():
    base = json.loads((HERE/"results.json").read_text())
    lef = SURF/"layout/alternate.lef"
    names = ("surf_tx2", "surf_tx4", "sxor3")
    extra = footprints(lef, {k:k for k in names})
    layout = base["dual_rail_footprints"] | extra
    rows = {var:{name:compare(name, var, base["references"], layout)
                 for name in ("dot4", "tile")} for var in ("staggered", "fanout", "fused")}
    tapered = compare("tile", "fanout", base["references"], layout, period=850, taper=True)
    return dict(variants=rows, tapered_fanout_850ps=tapered,
                alternate_footprints=extra, lef_sha256=digest(lef),
                script_sha256=digest(Path(__file__)))


if __name__ == "__main__":
    dest = PHYSICAL/"build/surfing/area"
    dest.mkdir(parents=True, exist_ok=True)
    data = report()
    (dest/"variants.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    for key, rows in data["variants"].items():
        for name, row in rows.items():
            print(f"{key} {name}: {row['transistor_count']} MOS, estimated {row['prefill_um2']:.0f} um^2")
