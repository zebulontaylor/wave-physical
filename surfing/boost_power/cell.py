"""Reproduce two rejected sizing trials with fixed internal parasitics."""

from collections import Counter
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "relay_trim/trimmed.spice"
CARRY = {"smaj", "sxor", "sxor3"}


def preview(mode):
    """Start with boost only on the parity gates. Keep surviving junction geometry."""
    pull_down, reset, boost = {
        "no_boost": (0.65, 0.95, 0),
        "parity_only": (0.75, 1.2, 0.45),
    }[mode]
    result = []
    counts = Counter()
    for line in SOURCE.read_text().splitlines():
        parts = line.split()
        if line.startswith(".subckt"):
            master = parts[1]
        if line.startswith("X") and master in CARRY:
            gate, terminals = parts[2], {parts[1], parts[3]}
            nfet = "nfet" in parts[5]
            if gate == "fast" and nfet:
                if "vdd" not in terminals or not terminals & {"yt", "yf"}:
                    raise ValueError(line)
                counts[master, "boost"] += 1
                if not boost:
                    continue
                width = boost
            elif gate == "fast":
                width = reset
                counts[master, "precharge"] += 1
            elif nfet and gate in {"gt", "gf"} and terminals & {"yt", "yf"}:
                width = pull_down
                counts[master, "fall"] += 1
            else:
                result.append(line)
                continue
            old, = (k for k in parts if k.startswith("w="))
            line = line.replace(old, f"w={width:g}")
        result.append(line)
    expected = {(m, role): 2 for m in CARRY for role in ("precharge", "fall")}
    expected.update({(m, "boost"): 2 for m in ("sxor", "sxor3")})
    if counts != expected:
        raise ValueError("Unexpected inventory of rail devices")
    return "\n".join(result) + "\n"
