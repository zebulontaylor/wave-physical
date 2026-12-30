"""Price the cell edits on the drawn tile, starting with the routed area."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

SURF = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SURF.parent))

from surfing.area.estimate import footprints


def estimate(routed, trial):
    ann = trial["annotation"]
    if (not routed["routed"] or ann["layout_cells"] != "all"
            or ann["graph_sha256"] != routed["sha256"]["graph.json"]
            or ann["spef_sha256"] != routed["sha256"]["routed.spef"]
            or set(ann["routed_tx"]) != set(routed["tx_drive"])
            or ann["parallel_gains"] != routed["boost"]):
        raise ValueError("need the connected trial on the drawn route")
    hashes, areas = {}, {}

    def read(lib, names, source=None):
        path = SURF/lib
        hashes[lib] = sha256(path.read_bytes()).hexdigest()
        if source and hashes[lib] != routed[source+"_sha256"]:
            raise ValueError(f"routed abstract changed at {lib}")
        cells = footprints(path, {name:name for name in names})
        areas.update({name:cell["area_um2"] for name, cell in cells.items()})

    sized = {k: n for k, n in ann["drive_counts"].items() if not k.endswith("_x1")}
    read("layout/raised.lef", ("sand", "sbuf", "smaj", "sxor"), "layout")
    read("layout/support.lef", ("inv", "surf_tx"), "support")
    read("drive/tx.lef", ("surf_tx_drive",), "tx")
    read("drive/sized.lef", sized)
    read("drive/wsbuf_raised.lef", ("wsbuf",))
    read("drive/wsxor_raised.lef", ("wsxor",))
    read("layout/drive.lef", ("inv_130",))
    for old, new in (("sbuf", "wsbuf"), ("sxor", "wsxor"), ("inv", "inv_130")):
        if areas[old] != areas[new]:
            raise ValueError(f"footprint mismatch for {new}")
    for op in ("sand", "sbuf", "sxor", "smaj"):
        count = sum(n for k, n in ann["drive_counts"].items() if k.startswith(op+"_"))
        if count != routed["counts"][op]:
            raise ValueError(f"wrong {op} count")
    extra_tx = set(ann["extra_tx"])
    placed_tx = set(ann["routed_tx"])
    if extra_tx & placed_tx or extra_tx | placed_tx != set(ann["tx_drive_ff"]):
        raise ValueError("transmitter plan is inconsistent")

    data = sum(n*(areas[k]-areas[k.rsplit("_", 1)[0]]) for k, n in sized.items())
    tx = len(extra_tx)*(areas["surf_tx_drive"]-areas["surf_tx"])
    delay = [ann[key] for key in ("stretch", "stretch_tx")]
    added = sum(item["inverters"] for item in delay)
    timing = added*areas["inv"]
    if abs(timing-sum(item["area_um2"] for item in delay)) > 1e-5:
        raise ValueError("extra inverter area disagrees with timing model")

    start = routed["cell_area_um2"]
    return dict(deck_sha256=trial["deck_sha256"], graph_sha256=ann["graph_sha256"],
                routed_cell_area_um2=start, routed_core_area_um2=routed["placed_core_area_um2"],
                stronger_gates=sum(sized.values()), data_delta_um2=round(data, 6),
                extra_tx=len(extra_tx), tx_delta_um2=round(tx, 6),
                extra_inverters=added, timing_delta_um2=round(timing, 6),
                modeled_extra_wire_ff=round(sum(item["wire_ff"] for item in delay), 6),
                estimated_cell_area_um2=round(start+data+tx+timing, 6),
                lef_sha256=hashes)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    route = json.loads((SURF/"wires/full_raised.json").read_text())
    print(json.dumps(estimate(route, json.loads(args.report.read_text())), indent=2))
