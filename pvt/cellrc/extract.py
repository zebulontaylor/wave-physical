"""Extract HD internal capacitance and junction geometry in schematic pin order."""

from collections import Counter
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from pvt.analog import monitor
from surfing.reference import hd

BUILD = ROOT / "build/pvt/cellrc"
TOOLS = ROOT / "build/surfing/layout"
MAGIC = TOOLS / "tools/bin/magic"
TECH = TOOLS / "pdk/sky130A.tech"
LAYOUT = ROOT / "surfing/layout/results.json"
GEOMETRY = ROOT / "surfing/area/hd.json"
VIEWS = {"monitor.spice": ("dlygate4sd3_1", "inv_1", "dfxtp_1", "clkbuf_4"),
         "oscillator.spice": ("clkinv_2", "clkinv_4", "nand2_1", "and2_1", "a22oi_1"),
         "clock.spice": ("clkdlybuf4s25_1",),
         "tile.spice": ("nor2_1", "o22ai_1", "bufinv_16", "clkinvlp_4", "dfxtp_2", "inv_6",
                        "inv_8", "xnor2_1", "xor2_1"),
         "delay.spice": ("dlymetal6s6s_1", "dlymetal6s4s_1"),
         "mixed.spice": ("dlygate4sd1_1",)}
# These delay cells are absent from the tile inventory in surfing/area/hd.json.
EXTRA = {
    "dlygate4sd1_1": {
        "gds": "66a2534259d3ed47af1720b4c572d0c18abdd4d9a84a371d0464d3272736359f",
        "spice": "0961965cc1a9ec2d20ad32ab3e0692cfa0cbbe2f8c1f5c85cc3b9e30e702dfa7"},
    "dlymetal6s6s_1": {
        "gds": "d26db75fe6d61162d16b30fc68b3a1a1e6762898f58069935bc24ea695845f76",
        "spice": "b6530129e6b2f134b8da898e20f7a8e763bf712c3061cf69b2cedf1d60a77bff"},
    "dlymetal6s4s_1": {
        "gds": "49a1c2c76a7d9941ea64b272f0e21bb0f979122d2d96c36fdf65c9ee01c7ecd1",
        "spice": "2cbf8fcce30a3d07f8843c7c84ff64f21ece880b4695655e183278610dec1028"},
}


def fetch(dest, cell, ext):
    path = dest / f"{cell}.{ext}"
    if not path.exists():
        url = f"{hd.HD}/cells/{cell.split('_')[0]}/{hd.PREFIX}{path.name}"
        with urlopen(url, timeout=30) as response:
            path.write_bytes(response.read())
    expected = (EXTRA[cell][ext] if cell in EXTRA
                else json.loads(GEOMETRY.read_text())["cells"][cell]["gds_sha256"])
    if hd.digest(path) != expected:
        raise ValueError(f"unexpected content in {path}")
    return path


def extract(dest, cell):
    name = hd.PREFIX + cell
    gds = fetch(dest, cell, "gds")
    script = dest / f"{cell}.tcl"
    script.write_text(f"""scalegrid 1 2
drc off
gds read {gds.name}
load {name}
select top cell
extract all
ext2spice lvs
ext2spice scale off
ext2spice cthresh 0
ext2spice
quit -noprompt
""")
    output = dest / f"{name}.spice"
    output.unlink(missing_ok=True)
    log = script.with_suffix(".log")
    with log.open("w") as stream:
        subprocess.run([MAGIC, "-dnull", "-noconsole", "-T", TECH, script.name],
                       cwd=dest, stdout=stream, stderr=subprocess.STDOUT, check=True,
                       env={**os.environ, "HOME": str(dest)})
    if "exttospice finished." not in log.read_text() or not output.is_file():
        raise ValueError(f"check {log}")
    return output.read_text()


def devices(text):
    """Keep the gate, bulk and unordered diffusion nets of each individual finger."""
    result = Counter()
    for row in text.splitlines():
        if row.startswith("X"):
            _, d, g, s, b, model, *params = row.split()
            # The HD schematic spells micrometre dimensions as e.g. w=420000u.
            values = {k: Decimal(v[:-1])*Decimal("1e-6") if v.endswith("u") else Decimal(v)
                      for k, v in (p.split("=") for p in params)}
            result[g, b, tuple(sorted((d, s))), model, values["w"], values["l"]] += 1
    return result


def translate(cell, layout, schematic):
    reference = devices(schematic)
    if not reference or devices(layout) != reference:
        raise ValueError(f"MOS connections or dimensions differ in {cell}")
    label = f".subckt {hd.PREFIX}{cell} "
    pins = schematic.split(label)[1].splitlines()[0].split()
    if sorted(layout.split(label)[1].splitlines()[0].split()) != sorted(pins):
        raise ValueError(f"wrong ports for {cell}")
    rows = [f".subckt {cell} " + " ".join(pins)]
    for row in layout.splitlines():
        if row.startswith("X"):
            # Apply hd.translate's pass-FET substitution only after matching device types.
            if "special_nfet" in row:
                if cell not in ("dfxtp_1", "dfxtp_2") or "l=0.15 w=0.36 " not in row:
                    raise ValueError(row)
                row = row.replace("special_nfet", "nfet")
            rows.append("M" + row[1:].replace(" l=", "__model l=")
                        + " nrd=0 nrs=0 sa=0 sb=0 sd=0 nf=1")
        elif row.startswith("C"):
            if not row.endswith(" 0"):
                rows.append(row)
        elif row and not row.startswith(("*", ".subckt", ".ends")):
            raise ValueError(row)
    return "\n".join(rows + [".ends", ""])


def build(dest):
    setup = json.loads(LAYOUT.read_text())
    if (subprocess.check_output([MAGIC, "--version"], text=True).strip() != setup["magic"]
            or {p.name: hd.digest(p) for p in TECH.parent.glob("sky130A*.tech")}
            != setup["sky130A_sha256"]):
        raise ValueError("Magic or SKY130A inputs changed")
    dest.mkdir(exist_ok=True, parents=True)
    monitor.stage(dest / "reference", "tt")
    for filename, cells in VIEWS.items():
        parts = []
        for cell in cells:
            source = dest / "reference" if cell == "inv_1" else hd.CACHE
            path = fetch(dest, cell, "spice") if cell in EXTRA else source / f"{hd.PREFIX}{cell}.spice"
            schematic = path.read_text()
            if not parts:
                parts.append(schematic.split(".subckt ")[0].rstrip()+"\n")
            parts.append(translate(cell, extract(dest, cell), schematic))
        output = dest / filename
        output.write_text("\n".join(parts))
        if output.read_bytes() != (HERE / filename).read_bytes():
            raise ValueError(f"{output} differs from the saved view")
        print(f"{output} matches all {len(cells)} cells")


if __name__ == "__main__":
    build(BUILD / "extract")
