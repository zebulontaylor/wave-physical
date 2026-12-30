"""Replay the coupled dot with wire resistance removed in two extractions."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.rc_crosscheck.compare import BUILD, bind_wires, digest, distributed, load
from surfing.padfree.run import stage, simulate

VIEWS = ("flat", "composed")
TRIALS = ("tt640", "tt680", "carry680", "challenge")


def prepare(top, view, trial="tt640"):
    """Preserve the reviewed TT stimuli, Q loads, transistor models and time grid."""
    route, graph, _, _, _, count, reference, export = load(top)
    d = distributed(route, trial)
    if view == "distributed":
        return d
    if trial != "tt640":
        reference = dict(deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                         fixed_read_ps=d["carry_read_ps"])
    return collapse(route, graph, d, view, count, reference, export)


def collapse(route, graph, d, view, count, reference, export):
    # Contract the same resistor components used for the capacitance inventory.
    # Every mutual card still has its two original conductor endpoints.
    owners, wires = bind_wires(graph, d["deck"])
    lines = d["deck"].splitlines()
    cells = []
    drive = []
    for i, line in enumerate(lines):
        if i and line.startswith("X"):
            cell, *pins, kind = line.split()
            cells.append(" ".join([cell, *(owners[k] for k in pins), kind]))
        elif not line.startswith((".include", ".save", "Rrc", "Crc")):
            drive.append(line)
    if len(cells) != 387 or count != 4968 or len(wires) != sum(
            line.startswith("Crc") for line in lines):
        raise ValueError("changed transistor or wire inventory")
    if view == "flat":
        include = BUILD/"assembly"/route.name.removeprefix("dot4_")/"flat.inc"
        devices = ['.include "flat.inc"']
        d["cell_files"] = {"flat.inc": include.read_text()}
        if digest(include) != export["sha256"]["flat.inc"]:
            raise ValueError("changed flat include")
        cap_count = export["cards"]["coupling"] + export["cards"]["supply"]
    elif view == "composed":
        devices = [f'.include "{name}"' for name in d["cell_files"]]
        devices.extend(cells)
        devices.extend(f"Crc{i} {a} {b} {v:.12g}f" for i, (a, b, v) in enumerate(wires))
        cap_count = len(wires)
    else:
        raise ValueError(f"unknown view {view}")
    probes = sorted(graph["nets"])
    saves = [".save i(vdd)"]
    saves.extend(".save " + " ".join(f"v({n})" for n in probes[i:i+24])
                 for i in range(0, len(probes), 24))
    drive.insert(drive.index("Vdd vdd 0 1.8"), '.include "models.spice"')
    index = drive.index(".control")
    deck = "\n".join(drive[:index] + devices + saves + drive[index:])+"\n"
    annotation = dict(view=view, route=route.name, models="tt", wire_resistors=0,
                      combined_mos=count, composed_wire_caps=cap_count if view == "composed" else 0,
                      flat_caps=cap_count if view == "flat" else 0,
                      reference_deck_sha256=reference["deck_sha256"],
                      graph_sha256=digest(route/"graph.json"),
                      waveform_sha256=sha256("\n".join(drive).encode()).hexdigest())
    return dict(d, deck=deck, annotation=annotation, carry_read_ps=reference["fixed_read_ps"])


def run(top, folder, views=None, trial="tt640"):
    if views is None:
        views = ("distributed", "flat") if trial == "challenge" else VIEWS
    for view in views:
        d = prepare(top, view, trial)
        name = trial if trial == "challenge" else top if trial == "tt640" else top+"_"+trial
        dest = folder / (name+"_"+view)
        stage(d, dest)
        print("Starting", dest, d["annotation"], flush=True)
        simulate(dest)
        print("Completed", dest, flush=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--top", choices=("pack134", "padfree", "folded"), default="pack134")
    parser.add_argument("--view", choices=(*VIEWS, "distributed"), help="run only this view")
    parser.add_argument("--trial", choices=TRIALS, default="tt640")
    args = parser.parse_args()
    run(args.top, args.folder, (args.view,) if args.view else None, args.trial)
