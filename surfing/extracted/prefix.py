"""Inspect the complete sample rows of the interrupted drawn-tile trace."""

from argparse import ArgumentParser
from array import array
from ast import literal_eval
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.tile.run import analog, graph


def read_prefix(path):
    """An interrupted binary write can leave part of a row and an unset count."""
    with path.open("rb") as f:
        header = {}
        for row in f:
            key, value = row.decode().strip().split(":", 1)
            header[key] = value.strip()
            if key == "Variables":
                break
        if (header["Flags"] != "real" or header["Plotname"] != "Transient Analysis"
                or int(header["No. Points"]) != 0):
            raise ValueError("expected an unfinished real transient")
        count = int(header["No. Variables"])
        names = []
        for i in range(count):
            j, name, kind = f.readline().decode().split()
            if int(j) != i or kind != ("current" if name == "i(vdd)" else "voltage" if i else "time"):
                raise ValueError("bad variable table")
            names.append(name.removeprefix("v(").removesuffix(")"))
        if names[0] != "time" or len(set(names)) != count or f.readline() != b"Binary:\n":
            raise ValueError("bad trace header")
        data = array("d")
        rows, tail = divmod(path.stat().st_size-f.tell(), count*data.itemsize)
        data.fromfile(f, rows*count)
    if not rows or not all(map(isfinite, data)):
        raise ValueError("missing or invalid samples")
    time = [v*1e12 for v in data[::count]]
    if time[0] != 0 or any(a >= b for a, b in zip(time, time[1:])):
        raise ValueError("bad sample times")
    meta = dict(samples=rows, columns=count, last_ps=round(time[-1], 3),
                ignored_tail_bytes=tail, samples_sha256=sha256(data).hexdigest())
    return meta, {name:data[i::count] for i, name in enumerate(names) if i}


def report(dest):
    deck = sha256((dest/"run.sp").read_bytes()).hexdigest()
    target = json.loads(Path(__file__).with_name("evidence").joinpath("raised_area.json").read_text())
    if deck != target["deck_sha256"]:
        raise ValueError("the prefix report applies only to the recorded 1.2 ns tile deck")
    metadata = dest.with_suffix(".log").read_text().splitlines()[0]
    annotation = literal_eval(metadata[metadata.index("{"):])
    if annotation["graph_sha256"] != target["graph_sha256"]:
        raise ValueError("route and deck disagree")
    partial, signals = read_prefix(dest/"trace.raw")
    if partial["last_ps"] >= 1400:
        raise ValueError("this first-launch check must end before the next launch")

    def peaks(group):
        pairs = [(max(signals[pin]), pin) for pin in group]
        value, name = min(pairs)
        return dict(reached_90pct=sum(v >= .9*1.8 for v, _ in pairs),
                    lowest_peak_v=round(value, 5), pin=name)

    tile = graph.build("tile")
    levels = [tile["inputs"]]
    for node in tile["nodes"]:
        while len(levels) <= node["level"]:
            levels.append([])
        levels[node["level"]].append(node["id"])
    stages = [dict(level=i, pairs=len(bank), data=peaks(f"n{j}" for j in bank),
                   timing=peaks(f"f{j}" for j in bank)) for i, bank in enumerate(levels)]
    return dict(verdict="incomplete", **partial, deck_sha256=deck,
                includes_sha256={p.name:sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(dest.glob("*.spice"))},
                annotation=annotation, levels=stages, scheduled_reads_ps=[2600, 3800, 5000],
                planned_words=[hex(w) for w in analog("tile")[:3]], reads=[])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    print(json.dumps(report(args.dest), indent=2, allow_nan=False))
