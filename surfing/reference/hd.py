"""Translate pinned SKY130 HD cell transistors into shared ngspice model bins."""

from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.request import urlopen

from surfing import sweep
from surfing.tile import shared

HERE = Path(__file__).resolve().parent
BUILD = sweep.BUILD / "reference"
CACHE = BUILD / "cache"
REV = "9cb2d7cb8ed4619094263614039a61b6b2d22a88"
HD = f"https://raw.githubusercontent.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/{REV}"
PREFIX = "sky130_fd_sc_hd__"
HVT = "sky130_fd_pr__pfet_01v8_hvt__"
PR = "sky130_fd_pr__"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fetch():
    sweep.fetch_models()
    CACHE.mkdir(parents=True, exist_ok=True)
    names = []
    for line in (HERE / "models.sha256").read_text().splitlines():
        checksum, name = line.split()
        if name.startswith(PREFIX):
            family = name.removeprefix(PREFIX).split("_")[0]
            url = f"{HD}/cells/{family}/{name}"
            names.append(name.removeprefix(PREFIX).removesuffix(".spice"))
        else:
            url = f"{sweep.MODELS}/cells/pfet_01v8_hvt/{name}"
        path = CACHE / name
        if not path.exists():
            with urlopen(url, timeout=30) as f:
                data = f.read()
            if sha256(data).hexdigest() != checksum:
                raise ValueError(f"unexpected content at {url}")
            path.write_bytes(data)
        if digest(path) != checksum:
            raise ValueError(f"unexpected cached model {name}")
    return names


def hvt_models(corner):
    # Apply the same zero-mismatch bin sharing as the pulse tile to HD's HVT PMOS.
    params = (CACHE / f"{HVT}{corner}.corner.spice").read_text().split(".include")[0]
    mismatch = (CACHE / f"{HVT}mismatch.corner.spice").read_text()
    model = (CACHE / f"{HVT}{corner}.pm3.spice").read_text()
    header, wrapper = model.split(".subckt ")
    _, definitions = wrapper.split(".model ", 1)
    slopes = re.findall(r"^\.param \w+_slope_spectre = (\S+)", header, re.M)
    definitions = definitions.split(".ends ")[0].replace("sqrt(l*w*mult)", "1")
    if not slopes or any(map(float, slopes)) or re.search(r"\b(l|w|mult)\b", definitions):
        raise ValueError("HVT bin definitions depend on the instance")
    return "\n".join([f".param {HVT}dlc_rotweak=0", params, mismatch, header, ".model " + definitions])


def translate(name, geometry):
    text = (CACHE / (PREFIX + name + ".spice")).read_text()
    header, body = text.split(".subckt ")
    label, *pins = body.splitlines()[0].split()
    if label != PREFIX + name:
        raise ValueError(f"incorrect subcircuit for {name}")
    lines = [header, f".subckt {name} " + " ".join(pins)]
    devices = {"n": [], "p": []}
    for row in body.splitlines()[1:]:
        if row == ".ends":
            break
        if name == "diode_2":
            # The model gives 0.4347 um² at 1.3459 fF/um² plus 2.64 um
            # of sidewall at 0.036001 fF/um. Use the zero-bias load.
            if row != "XD0 VNB DIODE sky130_fd_pr__diode_pw2nd_05v5 perim=2.64e+06 area=4.347e+11":
                raise ValueError("unexpected antenna diode")
            lines.append("Cj DIODE VNB 0.68f")
            continue
        inst, d, g, s, b, model, w, l = row.split()
        width = float(w.removeprefix("w=").removesuffix("u")) / 1e6
        length = float(l.removeprefix("l=").removesuffix("u")) / 1e6
        # The public primitive library has no special_nfet_01v8 model.
        # Use the standard 360 nm NFET bin for the four DFF pass devices.
        if model == PR + "special_nfet_01v8":
            if not name.startswith("dfxtp_") or (width, length) != (.36, .15):
                raise ValueError(f"unrecognized special device at {name}/{inst}")
            model = PR + "nfet_01v8"
        if model not in (PR + "nfet_01v8", PR + "pfet_01v8_hvt"):
            raise ValueError(f"unsupported primitive at {name}/{inst}")
        polarity = model[len(PR)]
        devices[polarity].append((round(width*1000), round(length*1000)))
        area, perimeter = .29*width, 2*(width+.29)
        lines.append(f"M{inst[1:]} {d} {g} {s} {b} {model}__model w={width} l={length}"
                     f" ad={area:g} as={area:g} pd={perimeter:g} ps={perimeter:g}"
                     " nrd=0 nrs=0 sa=0 sb=0 sd=0 nf=1")
    for polarity, gates in devices.items():
        widths = [w for w, l in gates]
        lengths = sorted({l for w, l in gates})
        if geometry[polarity] != dict(fingers=len(gates), width_nm=sum(widths),
                                      max_width_nm=max(widths, default=0), lengths_nm=lengths):
            raise ValueError(f"SPICE/GDS geometry mismatch at {name} {polarity}")
    return pins, "\n".join(lines + [".ends", ""])


def stage(dest, corner):
    """Write models.spice, and.spice and hd.spice. Return pin order by cell name."""
    names = fetch()
    shared.stage(dest, corner)
    geometry = json.loads((HERE.parent / "area/hd.json").read_text())["cells"]
    parts = [hvt_models(corner)]
    ports = {}
    for name in names:
        ports[name], cell = translate(name, geometry[name])
        parts.append(cell)
    (dest / "hd.spice").write_text("\n".join(parts))
    return ports
