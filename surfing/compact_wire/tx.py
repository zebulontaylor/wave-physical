"""Extract 32-site and 40-site TX4 layouts from the SKY130A geometry."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/"layout"))
from abstract import lef
from build import reproduce
import compare
from support import Static, static

ROOT = HERE.parents[1]/"build/surfing/compact_wire"
NAME = "surf_tx4"


class Selective(Static):
    """Share the next source diffusion, or return the last one along LI."""

    def diffusion(self, kind, x, width, supply=False, limit=10, skip=0):
        if 6210 <= x < 14260 and (x-6210) % 1150 == 0 and supply:
            start = 360 if kind == "n" else 5080-width
            self.rect(kind+"diff", x, start, x+230, start+width)
        else:
            super().diffusion(kind, x, width, supply, limit, skip)

    def contact(self, x, y):
        if x == 14260 and y in (0, 5440):
            center = 85 if not y else 5440-85
            self.wire("li", x-920, center, x, center)
        else:
            super().contact(x, y)


def transmitter(width, reset, fingers=0):
    pitch, sites = (1610, 40) if width > 1200 else (1150, 32)
    c = (Selective if fingers else Static)(NAME, sites)
    if width > 1200:
        c.tap(c.width-345)
    c.inverter(920, 550, "d", "db")
    c.nand(2070, 1350, reset, ("launch", "d"), "tb")
    c.nand(3680, 1350, reset, ("launch", "db"), "fb")
    tracks = dict(d=1490, launch=2030, db=2570, tb=3110, fb=3650)
    pins = dict(d=690, launch=2530)
    for i in range(8):
        x = 5290 + pitch*i
        pin = "tf"[i % 2]+str(i//2)
        wn = width*(2 if (fingers >> i) & 1 else 1)
        c.inverter(x, wn, "tb" if i % 2 == 0 else "fb", pin)
        tracks[pin] = 4520
        pins[pin] = x+460 if x % 460 else x+690
    c.connect(tracks, pins)
    return c


def extract(width, reset=1150, *, root=ROOT, fingers=0):
    if fingers and (not 0 < fingers < 256 or not 600 < width <= 1200):
        raise ValueError("expected a 32-site TX4 and an eight-bit finger mask")
    c = transmitter(width, reset, fingers)
    if width <= 1200 and lef([c]) != lef([static(NAME)]):
        raise ValueError("changed TX4 routing geometry")
    dest = root/(f"tx{width}_{reset}" + (f"_{fingers:02x}" if fingers else ""))
    reproduce(c, dest)
    raw = (dest/"readback"/f"{NAME}.spice").read_text()
    schematic = dest/"target.spice"
    ref = HERE.parent/"io/fanout.spice"
    target = (ref.read_text().replace("wn=0.95", f"wn={width/1000:g}")
              .replace("wp=1.15", f"wp={reset/1000:g}"))
    for i in range(8):
        if fingers & (1 << i):
            side = "tf"[i%2]
            name = f"{side}{i//2}"
            old = f"X{name} {side}b {name} vdd inv wn={{wn}}"
            target = target.replace(old, old.replace("{wn}", "{2*wn}"), 1)
    schematic.write_text(target)
    sources = [schematic if path == ref else path for path in compare.SCHEMATICS]
    with patch.object(compare, "SCHEMATICS", sources):
        view, count, _ = compare.extracted(NAME, raw)
    if count != (42 if width > 1200 else 26 + 2*fingers.bit_count()):
        raise ValueError("unexpected TX4 transistor count")
    path = dest/"fanout.spice"
    path.write_text(view)
    (dest/"fanout.lef").write_text(lef([c]))
    metadata = dict(output_wn_nm=width, output_wp_nm=2*width, reset_wp_nm=reset,
                    width_nm=c.width, area_um2=round(c.width*5440/1e6, 4),
                    drawn_fets=count, drc_errors=0, gds_roundtrip_match=True,
                    mos_graph_match=True, original_lef=lef([c]) == lef([static(NAME)]),
                    sha256={p.name:sha256(p.read_bytes()).hexdigest() for p in
                            (path, dest/"fanout.lef", schematic, dest/"surf_tx4.spice")})
    if fingers:
        metadata["doubled_outputs_mask"] = fingers
    (dest/"results.json").write_text(json.dumps(metadata, indent=2)+"\n")
    return path


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--width", type=int, default=1150, help="output NMOS width in nm")
    parser.add_argument("--reset", type=int, default=420, help="NAND PMOS width in nm")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    print(extract(args.width, args.reset, root=args.root))
