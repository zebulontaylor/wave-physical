"""Check the heaviest true and false transmitter wires with their attached cells."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_wire.run import ROUTE, BUILD, design, stimulus, annotate, layout, stage, simulate
from surfing.extracted.cone import cone, summary
from surfing.layout.deck import shared


def tune(d, reset, front, width):
    files = dict(d["cell_files"])
    files["fanout.spice"] = shared((BUILD/f"tx{width}_{reset}/fanout.spice").read_text())
    deck = d["deck"]
    if front in (50, 55):
        files["weak.spice"] = shared((Path(__file__).parents[1]/"layout/weak.spice").read_text())
        deck = deck.replace('.include "support.spice"', '.include "support.spice"\n.include "weak.spice"')
    deck = re.sub(r"^(Xb\d+_(?:neg0|clk1|neg1) .* inv_)080$", rf"\g<1>{front:03d}", deck, flags=re.M)
    return dict(d, deck=deck, cell_files=files)


def assist(d, route, threshold):
    """Attach an extra inverter to the overloaded TX rails on the original wiring."""
    rc = json.loads((route/"rc.json").read_text())
    records = {}
    template = d["cell_files"]["fanout.spice"]
    if template.count(".subckt") != 1:
        raise ValueError("expected a single TX4 cell")
    models = {}
    extra = {}

    def edit(match):
        ident = int(match[1])
        additions = []
        for i in range(4):
            for label, prefix in (("t", "t"), ("f", "n")):
                net = f"{prefix}{4*ident+i}"
                cap = rc[net]["cap_ff"]
                if cap > threshold:
                    size = 230 if cap > 1.6*threshold else 115
                    additions.append(f"X{label}{i} {label}b {label}{i} vdd inv_{size}")
                    extra[net] = size
        if not additions:
            return match[0]
        key = tuple(additions)
        if key not in records:
            alias = f"surf_tx4_{len(records)}"
            records[key] = alias
            models[alias] = template.replace("surf_tx4", alias).replace(".ends", "\n".join([*additions, ".ends"]))
        return match[0].replace("surf_tx4", records[key])

    text = re.sub(r"^Xtx(\d+) .* surf_tx4$", edit, d["deck"], flags=re.M)
    files = dict(d["cell_files"])
    files["fanout.spice"] += "".join(models.values())
    d["annotation"]["extra_inverters"] = extra
    return dict(d, deck=text, cell_files=files)


def probe(reset, front, period, offset, threshold=0, width=1150, measure=False):
    gates = [363, 378] if width == 1150 else [363, 378, 387]
    d, g = design()
    d = stimulus(d, 2, period, offset)
    stop = 200 + period + (1450 if threshold or width != 1150 else 1100)
    d = layout(cone(annotate(d, ROUTE), g, gates, stop), "strong")
    d = tune(d, reset, front, width)
    if threshold:
        d = assist(d, ROUTE, threshold)
    suffix = f"_{threshold}" if threshold else ""
    if width != 1150:
        suffix += f"_w{width}"
    dest = BUILD/f"probe_{reset}_{front}_{period}_{offset}{suffix}"
    if not measure:
        stage(d, dest)
        os.nice(10)
        simulate(dest)
    for name, text in d["cell_files"].items():
        if (dest/name).read_text() != text:
            raise ValueError(f"changed {name}")
    result = summary(d, dest, gates, stop)
    result.update(output_wn_nm=width, reset_wp_nm=reset, data_offset_ps=offset,
                  first_three_wn_nm=10*front, extra_drive_above_ff=threshold or None,
                  extracted_layout_matches=not threshold and width <= 1200,
                  verdict="fail" if any(c["failures"] for c in result["checks"].values())
                          else "pass")
    (dest/"results.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    print(dest, result["verdict"])
    return int(result["verdict"] == "fail")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("reset", type=int, help="TX NAND PMOS width (nm)")
    parser.add_argument("front", type=int, choices=[50, 55], help="ladder width (10 nm)")
    parser.add_argument("period", type=int, help="clock period (ps)")
    parser.add_argument("offset", type=int, help="data ramp center after root (ps)")
    parser.add_argument("--threshold", type=int, default=0, help="extra inverter above fF")
    parser.add_argument("--width", type=int, default=1150, help="TX output NMOS width (nm)")
    parser.add_argument("--measure", action="store_true")
    raise SystemExit(probe(**vars(parser.parse_args())))
