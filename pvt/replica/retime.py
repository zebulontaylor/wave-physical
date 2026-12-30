"""Replay burst timing at the measured rise and fall slew of the loaded output."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from budget import BUILD, LIB, load, margins
from layout import inspect
from pilot import cards, hd, measure, parameters
from slew import Tile, dump


def trace(folder, name, style, caps):
    stored = json.loads((folder / "measured.json").read_text())
    seen = measure(name, folder, style, stored["step_ps"], caps)
    if seen != stored:
        raise ValueError(f"stale trace at {name}")
    spec, _ = parameters(name)
    with TemporaryDirectory(dir=BUILD) as tmp:
        cards(Path(tmp), spec["process"], style)
        for model in ("models.spice", "hd.spice"):
            if hd.digest(Path(tmp) / model) != stored["hashes"][model]:
                raise ValueError(f"stale model {model} at {name}")
    return seen


def retime(route, traces, out, names, style="fixed"):
    layout = inspect(route, style)
    manifest, _ = load()
    tile = Tile()
    out.mkdir(parents=True, exist_ok=True)
    for name in names:
        work = out / name
        burst = trace(traces / name, name, style, layout["caps_ff"])
        library = LIB / manifest[name]["file"]
        if hd.digest(library) != manifest[name]["sha256"]:
            raise ValueError(f"unexpected Liberty file {library}")
        rise, fall = burst["slew_fs"]
        row = tile.measure(work, library, rise / 1000, fall / 1000)
        result = margins(row, burst["gated_fs"])
        dump(work / "checks.json", dict(burst=burst, timing=row, result=result))
        print(name, result["period_fs"], result["passed"], result["slack_fs"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", type=Path)
    parser.add_argument("traces", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("corners", nargs="+", choices=list(load()[0]))
    args = parser.parse_args()
    retime(args.layout, args.traces, args.out, args.corners)
