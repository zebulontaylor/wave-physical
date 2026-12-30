"""Measure SKY130 HD cell geometry. Run in KLayout with the paths in README.md."""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import pya


def measure(path):
    """Intersect diffusion with polysilicon. Each crossing counts as one finger."""
    layout = pya.Layout()
    layout.read(str(path))
    cell = layout.top_cell()
    if cell.name != path.stem or layout.dbu != .001:
        raise ValueError(f"Unexpected cell name or database unit in {path}")

    def layer(n):
        return pya.Region(cell.begin_shapes_rec(layout.layer(n, 20)))

    well = layer(64)
    gates = layer(65) & layer(66)
    stats = {}
    for polarity, region in (("n", gates - well), ("p", gates & well)):
        width_nm = []
        lengths = set()
        for poly in region.each():
            if not poly.is_box():
                raise ValueError(f"Non-rectangular gate in {path}")
            width_nm.append(poly.bbox().height())
            lengths.add(poly.bbox().width())
        stats[polarity] = dict(fingers=len(width_nm), width_nm=sum(width_nm),
                               max_width_nm=max(width_nm, default=0),
                               lengths_nm=sorted(lengths))
    return stats


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def collect():
    hd = Path(os.environ["SKY130HD"])
    gds = Path(os.environ["HDGDS"])
    lef = hd / "sky130hd_std_cell.lef"
    tlef = hd / "sky130hd.tlef"
    lib = hd / "sky130hd_tt.lib"
    rc = hd / "sky130hd.rc"
    hashes = {p.name: digest(p) for p in [lef, tlef, lib, rc, Path("surfing/area/measure_hd.py")]}
    metal = {}
    for layer in ["met2", "met4"]:
        cap = re.search(rf"-layer {layer} -capacitance (\S+)", rc.read_text())
        pitch = re.search(rf"LAYER {layer}\s+.*?PITCH (\S+)", tlef.read_text(), re.S)
        metal[layer] = dict(cap_ff_um=round(float(cap[1])*1000, 6), pitch_um=float(pitch[1]))
    site = re.search(r"SITE unithd\s+.*?SIZE (\S+) BY (\S+)", tlef.read_text(), re.S)
    width, height = map(float, site.groups())
    sizes = {s: (float(w), float(h)) for s, w, h in re.findall(
        r"^MACRO sky130_fd_sc_hd__(\w+)\s+.*?SIZE\s+(\S+) BY\s+(\S+)", lef.read_text(), re.M | re.S)}
    liberty = lib.read_text()
    if 'capacitive_load_unit(1.0000000000, "pf")' not in liberty:
        raise ValueError("Unexpected Liberty unit")
    references = {}
    names = set()
    for name in ["compact_cut15", "tile_cm3100", "tile_cm2700", "compact_mix1"]:
        netlist, = Path(f"build/trials/{name}/route").glob("*/routed.v")
        counts = Counter(re.findall(r"^\s*sky130_fd_sc_hd__(\w+)\s", netlist.read_text(), re.M))
        clock = Counter(re.findall(r"^\s*sky130_fd_sc_hd__(\w+)\s+clk(?:buf|load)", netlist.read_text(), re.M))
        references[name] = dict(sha256=digest(netlist), counts=counts, clock=clock)
        names.update(counts)
    families = {"inv", "buf", "clkbuf", "and2", "nand2", "or2", "nor2", "xor2", "xnor2", "maj3"}
    cells = {}
    for name, (w, h) in sizes.items():
        family = name.split("_")[0]
        if name not in names and family not in families:
            continue
        if abs(w / width - round(w / width)) > 1e-6 or h != height:
            raise ValueError(f"Off-site cell {name}")
        path = gds / f"cells/{family}/sky130_fd_sc_hd__{name}.gds"
        row = dict(sites=round(w/width), gds_sha256=digest(path), **measure(path))
        if family == "inv":
            pin = re.search(rf'cell \("sky130_fd_sc_hd__{name}"\).*?pin \("A"\)\s+\{{\s+'
                            r'capacitance : ([0-9.]+);', liberty, re.S)
            row["cap_ff"] = round(float(pin[1])*1000, 6)
        cells[name] = row
    if names - cells.keys():
        raise ValueError(f"Unmeasured macros {names - cells.keys()}")
    return dict(sha256=hashes, width_um=width, height_um=height,
                references=references, cells=cells, metal=metal)


result = collect()
Path("build/surfing/area/hd.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
