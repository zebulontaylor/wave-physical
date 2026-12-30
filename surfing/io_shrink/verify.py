"""Generate and verify the ten control cells used in cut2_folded."""

from argparse import ArgumentParser
from dataclasses import asdict
import json
from pathlib import Path
import subprocess

from squeeze import HERE, MASTERS, HEIGHT, synthesize
from fold import digest, generate, access, checked_deck, directions, macro
from build import MAGIC, TECH, invoke, reproduce

DEST = HERE.parents[1] / "build/surfing/io_shrink"


def compile_library(out):
    directory = Path(out).resolve() / "controls"
    access_dir = directory / "access"
    access_dir.mkdir(parents=True, exist_ok=True)
    lef, spice, report = (directory / ("controls." + ext) for ext in ("lef", "spice", "json"))
    for path in (lef, spice, report):
        path.unlink(missing_ok=True)
    schematic = directory / "source.spice"
    schematic.write_text(generate.example("narrow")[0])
    reference = json.loads((HERE.parent / "autocell/narrow.json").read_text())
    if digest(schematic) != reference["schematic_sha256"]:
        raise ValueError("The narrow source differs from the archived baseline")
    cells, abstracts, decks, records = [], [], [], {}
    for name in MASTERS:
        p, cell, stats = synthesize(schematic, name)
        pins = directions(p)
        original = reference["cells"][name]
        if list(p.ports) != original["ports"] or pins != original["directions"]:
            raise ValueError(f"Port order or direction changed for {name}")
        (directory / f"{name}.rows.json").write_text(json.dumps(asdict(p), indent=2) + "\n")
        (directory / f"{name}.svg").write_text(generate.drawing(cell, p, stats))
        reproduce(cell, directory)
        deck, caps = checked_deck(p, (directory / "readback" / f"{name}.spice").read_text())
        invoke(name, access(cell).script(), access_dir)
        cells.append(cell)
        abstracts.append(macro(cell, pins))
        decks.append(deck)
        devices = [dev for row in p.rows.values() for dev in row]
        records[name] = dict(
            width_um=cell.width / 1000,
            height_um=HEIGHT / 1000,
            area_um2=cell.width * HEIGHT / 1e6,
            ports=p.ports,
            directions=pins,
            pin_centres_nm=cell.pins,
            route=stats,
            drawn_fets=len(devices),
            logical_fets=len(p.devices),
            shared_diffusions=sum(q.share_left for q in devices),
            incident_wire_ff=caps,
            tcl_sha256=digest(directory / f"{name}.tcl"),
            gds_roundtrip_match=True,
            mos_graph_match=True,
            drc_errors=0,
            access_drc_errors=0,
        )
        print(name, cell.width // 460, "sites", flush=True)
    array = generate.abut(cells, directory)
    lef.write_text("VERSION 5.8 ;\n" + "".join(abstracts) + "END LIBRARY\n")
    spice.write_text("".join(decks))
    data = dict(
        profile="controls",
        cells=records,
        schematic_sha256=digest(schematic),
        abutment=array,
        magic=subprocess.check_output([MAGIC, "--version"], text=True).strip(),
        tech_sha256={p.name: digest(p) for p in sorted(TECH.parent.glob("sky130A*.tech"))},
        sha256={p.name: digest(p) for p in (lef, spice)},
    )
    report.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print(f"Verified {report}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEST, help="write results to DIR/controls")
    compile_library(parser.parse_args().out)
