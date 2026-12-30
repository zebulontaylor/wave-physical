"""Replace only the dot4_reg pulse-tree input, leaving all five clock edges at the DFFs."""

import json
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

DRIVER = "Xsp0 pin_xsp0_a 0 0 vdd vdd sp0 clkbuf_4"
HERE = Path(__file__).resolve().parent
MODEL_SHA256 = "a4dd825bb4736c99c87150940593acf1445f951ae34270390c36b61c4c60610f"


@dataclass(frozen=True)
class Gate:
    stages: int = 5
    delay_ff: float = 2
    interstage_ff: float = 1
    inverter: str = "inv_8"
    enable_ff: float = 8
    enable_ohm: float = 80


def branch(g):
    """Disable launches during drain with a delayed copy of the upper-word select."""
    nand = (HERE / "nand2_2.spice").read_bytes()
    if sha256(nand).hexdigest() != MODEL_SHA256:
        raise ValueError("changed transistor model")
    rows = ["Vgate vdd gated 0", "Hgate gate_amps 0 Vgate 1"]
    pin = "select"
    for j in range(g.stages):
        out = f"skip{j}"
        rows += [
            f"X{out} {pin} 0 0 gated gated {out} clkdlybuf4s25_1",
            f"C{out} {out} 0 {g.delay_ff:g}f",
        ]
        pin = out
    rows.extend(
        [
            f"Xpermit {pin} 0 0 gated gated permit_out clkinv_2",
            f"Cpermit0 permit_out 0 {g.enable_ff / 2:g}f",
            f"Rpermit permit_out permit {g.enable_ohm:g}",
            f"Cpermit1 permit 0 {g.enable_ff / 2:g}f",
            *nand.decode().splitlines(),
            "Xsp0n pin_xsp0_a permit 0 0 gated gated sp0n nand2_2",
            f"Csp0n sp0n 0 {g.interstage_ff:g}f",
            f"Xsp0o sp0n 0 0 gated gated sp0 {g.inverter}",
            ".save v(permit) v(sp0n) v(gate_amps)",
        ]
    )
    return rows


def patch(deck, gate, *, meter=True):
    rows = deck.splitlines()
    if rows.count(DRIVER) != 1:
        raise ValueError("expected one original xsp0 clock buffer on the dot4_reg route")
    if sum(line.startswith("Xburst_select ") for line in rows) != 1:
        raise ValueError("expected upper-word select from the burst clock")
    if sum(line.startswith("Xburst_clr_n burst_rst_n burst_tap13 ") for line in rows) != 1:
        raise ValueError("expected five clocks before select reset")
    i = rows.index(DRIVER)
    replacement = branch(gate)
    if not meter:
        # The full wrapper runs from one VDD node. Keep its DC topology and
        # integrate i(vdd) across the same supply in the two comparisons.
        replacement = [
            line.replace(" gated gated ", " vdd vdd ").replace(" v(gate_amps)", "")
            for line in replacement
            if not line.startswith(("Vgate ", "Hgate "))
        ]
    rows[i : i + 1] = replacement
    return "\n".join(rows) + "\n"


def hardware(gate):
    hd = json.loads((HERE.parent / "area/hd.json").read_bytes())
    counts = Counter(line.split()[-1] for line in branch(gate) if line.startswith("X"))
    pitch = hd["width_um"] * hd["height_um"]
    sites = sum(hd["cells"][k]["sites"] * n for k, n in counts.items())
    removed = hd["cells"]["clkbuf_4"]["sites"]
    return {
        "added": counts,
        "removed": {"clkbuf_4": 1},
        "added_area_um2": round(pitch * sites, 4),
        "net_area_um2": round(pitch * (sites - removed), 4),
        "nand2_2_sha256": MODEL_SHA256,
    }
