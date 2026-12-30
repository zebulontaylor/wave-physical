"""Share SKY130 BSIM4 model cards across devices of the same bin."""

from pathlib import Path
import re


SURF = Path(__file__).resolve().parents[1]
CACHE = SURF.parent / "build/surfing/models"


def stage(dest, corner):
    """After sweep.fetch_models(), write models.spice and and.spice into dest.

    The PDK puts all bin definitions inside each MOS subcircuit. In a large
    netlist that replicates the cards thousands of times. Here the only
    instance-dependent terms in those definitions are mismatch corrections
    multiplied by zero. Keep all bins and put all geometry on the devices.
    """
    if corner not in ("tt", "ff", "ss"):
        raise ValueError(corner)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    parts = [(CACHE / "lod.spice").read_text()]
    for polarity in "np":
        prefix = f"sky130_fd_pr__{polarity}fet_01v8__"
        name = prefix + corner
        params = (CACHE / f"{name}.corner.spice").read_text()
        model = (CACHE / f"{name}.pm3.spice").read_text()
        # Keep the corner and slope parameters in front of their model cards.
        parts.append(params.split(".include")[0])
        parts.append((CACHE / f"{prefix}mismatch.corner.spice").read_text())
        header, wrapper = model.split(".subckt ")
        _, definitions = wrapper.split(".model ", 1)
        slopes = re.findall(r"^\.param (\w+_slope_spectre) = (\S+)", header, re.M)
        if not slopes or any(float(value) for _, value in slopes):
            raise ValueError("model sharing requires disabled mismatch")
        parts.append(header)
        definitions = definitions.split(".ends ")[0].replace("sqrt(l*w*mult)", "1")
        if re.search(r"\b(l|w|mult)\b", definitions):
            raise ValueError("found instance-dependent model terms")
        parts.append(".model " + definitions)
    (dest / "models.spice").write_text("\n".join(parts))
    cells = (SURF / "and.spice").read_text()
    cells = cells.replace("Xfet", "Mfet").replace(
        "01v8 l", "01v8__model nrd=0 nrs=0 sa=0 sb=0 sd=0 nf=1 l")
    (dest / "and.spice").write_text(cells)
