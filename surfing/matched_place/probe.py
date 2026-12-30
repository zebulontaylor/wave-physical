"""Replay the measured surroundings of gate 149 and exchange one boundary at a time."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from collections import defaultdict
import heapq
import json
from pathlib import Path
import shutil

from surfing.compact_rc.measure import extrema
from surfing.extracted.run import simulate
from surfing.tile.trace import edges, events, payload_sha256, read_raw
from surfing.wires.report import digest
from .burst import result
from .profile import BASE, BURST
from .routed import MATCHED


class Trial:
    def __init__(self, root, design):
        stats = result(root, 600, design)
        if payload_sha256(root/"trace.raw") != stats["samples_sha256"]:
            raise ValueError("unexpected source trace")
        self.time, self.values = read_raw(root/"trace.raw", 5600)
        self.root = root
        self.deck = (root/"run.sp").read_text()
        self.edges = defaultdict(list)
        self.caps = []
        self.gates = {}
        for line in self.deck.splitlines():
            if line.startswith("Rrc"):
                _, a, b, ohms = line.split()
                self.edges[a].append((b, float(ohms), line))
                self.edges[b].append((a, float(ohms), line))
            if line.startswith("Crc"):
                self.caps.append(line.split())
            if line.startswith(("Xg149 ", "Xg194 ", "Xg195 ")):
                self.gates[line.split()[0]] = line
        if len(self.gates) != 3:
            raise ValueError("expected majority gate and both driven cells")
        self.live = {"t149", "n149"}
        self.resistors = set()
        todo = sorted(self.live)
        while todo:
            for other, _, row in self.edges[todo.pop()]:
                if other not in self.live:
                    self.live.add(other)
                    todo.append(other)
                self.resistors.add(row)

    def nearest(self, node):
        """Use the measured terminal with the lowest path resistance."""
        heap, seen = [(0., node)], set()
        while heap:
            cost, pin = heapq.heappop(heap)
            if pin in self.values:
                return pin
            if pin not in seen:
                seen.add(pin)
                for p, r, _ in self.edges[pin]:
                    if p not in seen:
                        heapq.heappush(heap, (cost+r, p))
        return None

    def pwl(self, node, signal):
        points = (f"{t:.12g}p {v:.10g}" for t, v in zip(self.time, self.values[signal], strict=True))
        return f"V{node} {node} 0 PWL("+ "\n+ ".join(points)+")"


def boundary(trial):
    """The third and fourth arrivals are both all-false at the majority cell."""
    def pair(positive, negative):
        traces = {k: edges(trial.time, trial.values[k], .9) for k in (positive, negative)}
        pulses = events((positive, negative), traces)
        if len(pulses) != 6 or any(bit for _, _, bit in pulses[2:4]):
            raise ValueError("unexpected local state across the reset failure")
        return pulses[2:4]

    inputs = [pair(f"pin_xg149_{key}t", f"pin_xg149_{key}f") for key in "abc"]
    old, new = pair("t149", "n149")
    ends = {key: round(o[0]+o[1], 3) for key, (o, _) in zip("abc", inputs)}
    starts = {key: n[0] for key, (_, n) in zip("abc", inputs)}
    assist = edges(trial.time, trial.values["f149"], .9)
    return dict(data_fall_ps=ends, data_rise_ps=starts, assist_fall_ps=assist["fall_ps"][2],
                majority_rise_ps=sorted(starts.values())[1],
                assist_to_majority_ps=round(sorted(starts.values())[1]-assist["fall_ps"][2], 3),
                output_low_ps=round(new[0]-old[0]-old[1], 3))


def replay(path, *, data, assist, wires, surroundings):
    """Keep actual devices on all three cells, clamping the two downstream outputs."""
    path.mkdir()
    for file in surroundings.root.glob("*.spice"):
        shutil.copy(file, path)
    lines = [surroundings.deck.split("Vclk ")[0], *surroundings.gates.values(),
             *sorted(wires.resistors)]
    fixed = {pin for row in surroundings.gates.values() for pin in row.split()[1:-2]}
    for pin in sorted(fixed-wires.live):
        source = data if pin.startswith("pin_xg149_") else assist if pin == "f149" else surroundings
        lines.append(source.pwl(pin, pin))
    loads = defaultdict(float)
    aliases = {}
    for name, a, b, value in wires.caps:
        if not wires.live.intersection((a, b)):
            continue
        if a not in wires.live:
            a, b = b, a
        if b != "0" and b not in wires.live:
            nearest = wires.nearest(b)
            tag = "direct" if nearest == b else "nearest" if nearest else "grounded"
            loads[tag] += float(value.removesuffix("f"))
            if nearest is None:
                b = "0"
            else:
                if nearest not in aliases:
                    label = aliases[nearest] = "z"+str(len(aliases))
                    lines.append(surroundings.pwl(label, nearest))
                b = aliases[nearest]
        lines.append(f"{name} {a} {b} {value}")
    lines.extend([".save v(t149) v(n149)", ".control", "set num_threads=1", ".endc",
                  ".tran 5p 5600p 0 5p", ".end", ""])
    (path/"run.sp").write_text("\n".join(lines))
    simulate(path)
    t, v = read_raw(path/"trace.raw", 5600)
    traces = {k: edges(t, volts, .9) for k, volts in v.items()}
    stats = extrema(t, v, traces)
    pulses = events(("t149", "n149"), traces)
    if len(pulses) != 6:
        raise ValueError("unexpected gate event count")
    valley = []
    for a, b in zip(pulses, pulses[1:]):
        indices = range(bisect_right(t, a[0]+a[1]), bisect_left(t, b[0]))
        valley.append(round(min(max(v["n149"][j], v["t149"][j]) for j in indices), 5))
    return dict(reset_v=valley, external_coupling_ff={k: round(v, 6) for k, v in loads.items()},
                samples_sha256=payload_sha256(path/"trace.raw"), deck_sha256=digest(path/"run.sp"),
                pair=stats, pulses=sum(len(x["rise_ps"]) for x in traces.values()))


def compare(root, output, control=BURST):
    original, matched = Trial(control, BASE), Trial(root, MATCHED)
    output.mkdir()
    stats = {"full_crossings": {"original": boundary(original), "matched": boundary(matched)}}
    for name in ("original", "matched", "data", "assist", "wires"):
        config = {k: original if name in ("original", k) else matched
                  for k in ("data", "assist", "wires", "surroundings")}
        stats[name] = replay(output/name, **config)
    return stats


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("matched", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--control", type=Path, default=BURST)
    args = parser.parse_args()
    print(json.dumps(compare(args.matched, args.output, args.control), sort_keys=True, indent=2))
