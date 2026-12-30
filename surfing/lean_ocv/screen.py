"""Measure the effect of opposite row offsets on isolated gates at TT."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean import characterize, connected
from surfing.lean_ocv.offsets import BUILD, alter, devices, verify
from surfing.tile.measure import span
from surfing.tile.trace import payload_sha256, read_raw


def cases(profile):
    for op, fets in devices(profile).items():
        for phase, skew in [(0, 0), (-30, 0), (30, 0), (0, 30), (None, 0)]:
            deck, starts, words, stop = characterize.create(op, "tt", 11, phase, skew)
            for mv in [0, -25, 25]:
                shifts = {f"@m.xcell.{fet}[delvto]": mv/1000 for fet in fets if mv}
                source = alter(deck, shifts)
                info = dict(op=op, phase_ps=phase, skew_ps=skew, mv=mv,
                            deck_sha256=sha256(source.encode()).hexdigest())
                yield info, shifts, source, starts, words, stop


def screen(profile):
    folder = BUILD / profile / "screen"
    rows = []
    for info, shifts, source, starts, words, stop in cases(profile):
        connected.simulate(dict(deck=source, libs=[], corner="tt"), profile, folder, False)
        log = (folder / "run.log").read_text()
        verify(shifts, log)
        path = folder / "trace.raw"
        t, v = read_raw(path, stop)
        row = characterize.check(info["op"], "tt", starts, words, t, v)
        if info["mv"] == 0:
            nominal = row.get("rises_ps")
        elif nominal and "rises_ps" in row:
            row["delta_ps"] = span([a-b for a, b in zip(row["rises_ps"], nominal, strict=True)])
        row.pop("rises_ps", None)
        rows.append(dict(info, **row, samples_sha256=payload_sha256(path)))
        print(info["op"], info["phase_ps"], info["skew_ps"], info["mv"], row, flush=True)
    return dict(profile=profile, load_ff=11, corner="tt", period_ps=480,
                ngspice=re.search(r"(ngspice-\S+) done", log)[1],
                includes_sha256={p.name: sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(folder.glob("*.spice"))}, results=rows)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("strong_gds", "joined_gds", "inset_gds"))
    data = screen(parser.parse_args().profile)
    (BUILD / data["profile"] / "screen.json").write_text(
        json.dumps(data, indent=2, allow_nan=False)+"\n")
