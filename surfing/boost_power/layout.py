"""Build a folded family with weaker bias and independently sized output inverters."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.relay_trim import layout

fold = layout.fold


def source(drive=False):
    """Size the PMOS independently of the output NMOS for the extra drive option."""
    src = layout.source("relay_and")
    before = "Xboost vdd fast y ndev w=0.8\nXout g y vdd inv wn=1"
    if src.count(before) != 1:
        raise ValueError("Expected the shared srail boost and inverter")
    after = "Xboost vdd fast y ndev w=0.45\n"
    if drive:
        src = src.replace(".subckt sxor3 ", ".subckt sxor3_drive ")
        after += "Xdown y g 0 ndev w=1\nXup1 y g vdd pdev w=1.4\nXup2 y g vdd pdev w=1.4"
    else:
        after += "Xdown y g 0 ndev w=0.75\nXup y g vdd pdev w=2"
    return src.replace(before, after)


def build(dest, drive=False):
    fixture = dest / "access"
    fixture.mkdir(parents=True, exist_ok=False)
    src = dest / "source.spice"
    src.write_text(source(drive))
    cells, models, macros = [], [], []
    records = {}
    for name in (("sxor3_drive",) if drive else layout.KINDS):
        if drive:
            placement, cell, _, route, _ = fold.generate.compile_cell([src], name)
        else:
            placement, cell, route = layout.synthesize(src, name)
        pins = fold.directions(placement)
        fold.reproduce(cell, dest)
        extracted = (dest / "readback" / f"{name}.spice").read_text()
        body, caps = fold.checked_deck(placement, extracted)
        fold.invoke(name, fold.access(cell).script(), fixture)
        cells.append(cell)
        models.append(body)
        macros.append(fold.macro(cell, pins))
        records[name] = dict(
            ports=placement.ports, directions=pins, pin_centres_nm=cell.pins,
            width_um=cell.width / 1000, height_um=fold.HEIGHT / 1000,
            area_um2=cell.width * fold.HEIGHT / 1e6,
            drawn_fets=sum(map(len, placement.rows.values())),
            logical_fets=len(placement.devices), incident_wire_ff=caps,
            route=route, tcl_sha256=fold.digest(dest / f"{name}.tcl"),
            drc_errors=0, access_drc_errors=0, gds_roundtrip_match=True, mos_graph_match=True,
        )
        print(name, cell.width // 460, "sites", flush=True)
    abutment = fold.generate.abut(cells, dest)
    profile = "drive" if drive else "weak"
    spice, lef = dest / f"{profile}.spice", dest / f"{profile}.lef"
    spice.write_text("".join(models))
    lef.write_text("VERSION 5.8 ;\n" + "".join(macros) + "END LIBRARY\n")
    info = dict(
        profile=profile, cells=records, abutment=abutment,
        boost_um=0.45, pull_down_um=1 if drive else 0.75,
        schematic_sha256=fold.digest(src), tech_sha256=fold.digest(fold.TECH),
        sha256={p.name: fold.digest(p) for p in (spice, lef)},
    )
    (dest / f"{profile}.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--drive", action="store_true")
    args = parser.parse_args()
    build(args.dest.resolve(), args.drive)
