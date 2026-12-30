"""Check the simulator's PMOS and NMOS delvto signs with a loaded inverter."""

import sys
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.lean_tracking import design
from surfing.tile.trace import edges, payload_sha256, read_raw

OFFSETS = {"base": (0, 0), "nslow": (25, 0), "nfast": (-25, 0), "pslow": (0, -25), "pfast": (0, 25)}


def fixture():
    setup = design.nominal()["deck"].split('.include "dual.spice"')[0]
    header = "SKY130 threshold sign control\n" + setup.split("\n", 1)[1]
    drive = design.family.sweep.source("in", "in 0", [300, 1150], 400)
    rows = [header, "Vdd vdd 0 1.8", drive]
    shifts = {}
    for tag, offsets in OFFSETS.items():
        rows += [f"X{tag} in {tag} vdd inv wn=0.95", f"C{tag} {tag} 0 20f"]
        for kind, delta in zip("np", offsets, strict=True):
            if delta:
                shifts[f"@m.x{tag}.x{kind}.mfet[delvto]"] = delta / 1000
    rows += [
        ".save v(in) " + " ".join(f"v({p})" for p in OFFSETS),
        ".control",
        "set num_threads=1",
        "tran 1p 2200p 0 1p",
        "write trace.raw all",
        "quit",
        ".endc",
        ".end",
        "",
    ]
    return design.alter("\n".join(rows), shifts), shifts


def measure(saved):
    folder = design.BUILD / "sign"
    deck, shifts = fixture()
    design.connected.simulate(
        {"deck": deck, "libs": [], "corner": "tt"}, design.PROFILE, folder, saved
    )
    design.verify(shifts, (folder / "run.log").read_text())
    t, v = read_raw(folder / "trace.raw", 2200)
    source = edges(t, v["in"], 0.9)
    results = {}
    for name, (n, p) in OFFSETS.items():
        mark = edges(t, v[name], 0.9)
        delays = {}
        for event, cause in (("rise_ps", "fall_ps"), ("fall_ps", "rise_ps")):
            delays[event] = [
                round(out - inp, 3) for out, inp in zip(mark[event], source[cause], strict=True)
            ]
            if len(delays[event]) != 2 or min(delays[event]) <= 0:
                raise ValueError(f"Missing inverter transition on {name}")
        results[name] = dict(n_mv=n, p_mv=p, **delays)
    return {
        "results": results,
        "deck_sha256": sha256(deck.encode()).hexdigest(),
        "samples_sha256": payload_sha256(folder / "trace.raw"),
        "includes_sha256": {
            f: sha256((folder / f).read_bytes()).hexdigest() for f in ("models.spice", "and.spice")
        },
    }
