"""Compare loaded timing branches with the same branches in a full tile."""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_wire.run import BUILD, ROUTE, prepare, stage, simulate, tune
from surfing.tile.trace import edges, payload_sha256, read_raw

# Selected from the lowest first-pulse peak at each affected ladder stage.
TARGETS = [573, 709, 910, 928, 1043, 1072, 1106, 1152, 1194, 1215]
PROFILES = {
    "fast": (55, 55, 80, 95, 115),
    "tail": (55, 55, 70, 80, 95, 115, 130),
    "even": (55, 55, 70, 80, 95, 115),
    "guard": (55, 55, 70, 80, 95, 95, 115, 115, 115, 95, 115),
}


def clock_cut(d, route):
    graph = json.loads((route/"graph.json").read_text())
    branches = {graph["branches"][f"f{i}"][0] for i in TARGETS}
    leaves = {p for p, (wire, _) in graph["branches"].items() if wire in branches}
    rows = d["deck"].replace("\n+ ", " ").split(".control\n")[0].splitlines()
    body, keep = [], {"clk"}
    adjacent = defaultdict(list)
    for line in rows:
        if line.startswith("Rrc"):
            _, a, b, _ = line.split()
            adjacent[a].append(b)
            adjacent[b].append(a)
        elif line.startswith(("Connected ", ".include", ".option", ".temp", ".param",
                              "Vdd ", "Vclk ")):
            body.append(line)
        elif line.startswith(("Xb", "Xp")):
            # Every shaper, branch and leaf inverter remains. Unselected
            # leaf outputs have neither their SPEF nor load cells.
            body.append(line)
            output = line.split()[-3]
            if not re.fullmatch(r"p\d+_\d+_l\d+", output) or output in branches:
                keep.add(output)
        elif line.startswith("Xg"):
            fields = line.split()
            if fields[-5] in leaves:
                fields[1:-5] = ["0"]*(len(fields)-6)
                body.append(" ".join(fields))
    if sum(s.startswith("Xg") for s in body) != len(leaves):
        raise ValueError("lost a fast pin load")
    stack = list(keep)
    while stack:
        for pin in adjacent[stack.pop()]:
            if pin not in keep:
                keep.add(pin)
                stack.append(pin)
    if not leaves <= keep:
        raise ValueError("missing routed clock node")
    for line in rows:
        if line.startswith(("Cpad", "Crc", "Rrc")) and line.split()[1] in keep:
            body.append(line)
    body += [f".save v({pin})" for pin in sorted(leaves)]
    body += [".control", "set num_threads=1", ".endc",
             f".tran {d['step_ps']}p 2800p 0 {d['step_ps']}p", ".end", ""]
    return dict(d, deck="\n".join(body), clock_pins=sorted(leaves))


def run(label, period, measure=False):
    d = prepare(ROUTE, "strong", 2, period, 100)
    d = clock_cut(tune(d, PROFILES[label]), ROUTE)
    folder = BUILD/f"clock_{label}_{period}"
    if not measure:
        stage(d, folder)
        simulate(folder)
    if (folder/"run.sp").read_text() != d["deck"]:
        raise ValueError("clock deck changed")
    for key, text in d["cell_files"].items():
        if (folder/key).read_text() != text:
            raise ValueError(f"wrong model {key}")
    t, s = read_raw(folder/"trace.raw", 2800)
    results = {p:edges(t, s[p], .9) for p in d["clock_pins"]}
    if any(len(v["peak_v"]) != 2 for v in results.values()):
        raise ValueError("expected two clock pulses per load")
    r = dict(period_ps=period, profile=PROFILES[label], targets=TARGETS, results=results,
             loads=len(results), deck_sha256=sha256(d["deck"].encode()).hexdigest(),
             samples_sha256=payload_sha256(folder/"trace.raw"),
             spef_sha256=d["annotation"]["spef_sha256"])
    (folder/"results.json").write_text(json.dumps(r, indent=2)+"\n")
    print(label, period, [(i, min(results[f"f{i}"]["peak_v"])) for i in TARGETS], flush=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES, nargs="+")
    parser.add_argument("--period", type=int, default=700)
    parser.add_argument("--measure", action="store_true")
    args = parser.parse_args()
    os.nice(10)
    for label in args.profile:
        run(label, args.period, args.measure)
