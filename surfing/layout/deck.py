"""Select fixed-size extracted cells for the connected ngspice decks."""

from decimal import Decimal


def remap(text):
    """Rewrite top-level inverter and pulse tap calls, leaving includes unchanged."""
    lines = []
    for line in text.splitlines(keepends=True):
        parts = line.lower().split()
        if parts and parts[0].startswith("x") and ("inv" in parts or "surf_tap" in parts):
            name, size = parts[-2:]
            allowed = {"inv": (70, 80, 95, 230, 240), "surf_tap": (240,)}
            if name not in allowed or not size.startswith("wn="):
                raise ValueError(f"Expected an explicit wn on {line}")
            width = Decimal(size[3:])*100
            if width not in allowed[name]:
                raise ValueError(f"No layout for {line}")
            line = line.rsplit(None, 2)[0] + f" {name}_{int(width):03d}" + ("\n" if line.endswith("\n") else "")
        lines.append(line)
    return "".join(lines)


def shared(text):
    """Use the shared BSIM4 model cards prepared by surfing.tile.shared.stage."""
    lines = []
    for line in text.splitlines(keepends=True):
        if line.lower().startswith("x"):
            if "01v8 l=" not in line:
                raise ValueError(f"Unexpected instance {line}")
            line = "M" + line[1:].replace("01v8 l=", "01v8__model nrd=0 nrs=0 sa=0 sb=0 sd=0 nf=1 l=")
        lines.append(line)
    return "".join(lines)
