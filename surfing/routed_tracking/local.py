"""Move one group of device gate voltages while replaying measured dot waveforms."""

import json
import re
import sys
from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from heapq import heappop, heappush
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.extracted.check import logic
from surfing.routed_tracking import fixture, measure
from surfing.tile.trace import edges, events, payload_sha256, read_raw

TARGETS = {64: "sand", 294: "sbuf"}
RANGE = 20
MODES = ("control", "release", "boost", "both")


def split(text, kind):
    """Separate MOS gate drives. Explicit capacitors keep the unmodified fast net."""
    (cell,) = re.findall(rf"^\.subckt {kind} .*?^\.ends$", text, re.MULTILINE | re.DOTALL)
    lines = cell.splitlines()
    lines[0] = lines[0].replace(kind, kind + "_split") + " release boost"
    seen = []
    for i, line in enumerate(lines):
        p = line.split()
        if line.startswith("M") and p[2] == "fast":
            p[2] = "release" if "pfet" in p[5] else "boost"
            seen.append(p[2])
            lines[i] = " ".join(p)
    if sorted(seen) != ["boost", "boost", "release", "release"]:
        raise ValueError(kind)
    return "\n".join(lines)


def boundary(deck, names):
    """Retain each output RC tree and its receiving transistors."""
    graph = defaultdict(dict)
    lines = deck.splitlines()
    for line in lines:
        if line.startswith("Rrc"):
            _, a, b, r = line.split()
            graph[a][b] = graph[b][a] = float(r)

    def nearest(pin):
        # Some aggressor interior points aren't saved. Use the closest voltage
        # recorded on that same net measured in ohms.
        seen = set()
        todo = [(0, pin)]
        while todo:
            r, x = heappop(todo)
            if x in names:
                return x, r
            if x not in seen:
                seen.add(x)
                for y, w in graph[x].items():
                    heappush(todo, (r + w, y))
        raise ValueError(f"No saved boundary signal on {pin}")

    wires = set()
    todo = {f"{p}{i}" for i in TARGETS for p in "tn"}
    while todo:
        x = todo.pop()
        wires.add(x)
        todo.update(graph[x].keys() - wires)
    pins = set()
    body = []
    mapped = {}
    receivers = []
    for line in lines:
        p = line.split()
        if line.startswith(("Crc", "Rrc")) and wires.intersection(p[1:3]):
            for k in (1, 2):
                x = p[k]
                if x != "0" and x not in wires:
                    p[k], dist = nearest(x)
                    if x != p[k]:
                        mapped[x] = (p[k], round(dist, 6))
                    pins.add(p[k])
            body.append(" ".join(p))
        if line.startswith("X") and wires.intersection(p[1:-1]):
            pins.update(set(p[1:-1]) - wires - {"vdd"})
            if p[0] in {f"Xg{i}" for i in TARGETS}:
                i = int(p[0][2:])
                body.append(" ".join(p[:-1]) + f" release{i} boost{i} {p[-1]}_split")
            else:
                receivers.append(p[0])
                body.append(line)
    if set(receivers) != {"Xg128", "Xg129", "Xrx0"}:
        raise ValueError(receivers)
    return body, sorted(pins), mapped


def shift(times, fast, delta):
    """Translate the entire 10–90% leading edge while fixing every falling ramp."""
    rises = edges(times, fast, 0.9)["rise_ps"]

    def warp(t):
        # Move points from −95 through +105 ps as a block. Blend back to
        # unshifted times on the low and high plateaus.
        x = t - min(rises, key=lambda r: abs(t - r))
        k = min(1, max(0, (x + 170) / 75), max(0, (185 - x) / 80))
        return t + k * delta

    changed = [warp(t) for t in times]
    for threshold in (0.18, 0.9, 1.62):
        old = edges(times, fast, threshold)
        new = edges(changed, fast, threshold)
        if (
            any(
                abs((b - a) - delta) > 0.002
                for a, b in zip(old["rise_ps"], new["rise_ps"], strict=True)
            )
            or old["fall_ps"] != new["fall_ps"]
        ):
            raise ValueError("Rise or fall mismatch")
    return changed


def source(name, t, v):
    points = " ".join(f"{x:.10g}p {y:.10g}" for x, y in zip(t, v, strict=True))
    return f"V{name} {name} 0 PWL({points})"


def circuit(d, t, v, mode, delta, step):
    deck = d["deck"]
    body, pins, mapped = boundary(deck, v)
    parts = [deck.split("Vclk clk 0 ", 1)[0].rstrip()]
    for i, kind in TARGETS.items():
        parts.append(split(d["cell_files"]["tight.spice"], kind))
        fast = v[f"f{i}"]
        for gate in ("release", "boost"):
            when = shift(t, fast, delta) if mode in (gate, "both") else t
            parts.append(source(gate + str(i), when, fast))
        parts.append(f".save v(t{i}) v(n{i}) v(release{i}) v(boost{i})")
    parts.extend(body)
    for pin in pins:
        parts.append(source(pin, t, v[pin]))
    parts.extend(
        [".control", "set num_threads=1", ".endc", f".tran {step}p 5800p 0 {step}p", ".end"]
    )
    return dict(d, deck="\n".join(parts) + "\n"), mapped


def record(dest, ref):
    t, v = read_raw(dest / "trace.raw", 5800)
    traces = {k: edges(t, x, 0.9) for k, x in v.items()}
    cells = {}
    for i in TARGETS:
        pair = (f"t{i}", f"n{i}")
        expected = [int(x > 0) for x in ref["rise_fs"]["drivers"][i]]
        issue = logic(pair, expected, traces, v, t, 1.8)
        if issue:
            raise ValueError((i, issue))
        cells[str(i)] = {
            "rise_ps": [x for x, w, b in events(pair, traces)],
            "rail": [b for x, w, b in events(pair, traces)],
            "min_peak_v": min(p for pin in pair for p in traces[pin]["peak_v"]),
            "release": traces[f"release{i}"],
            "boost": traces[f"boost{i}"],
        }
    return {
        "cells": cells,
        "samples_sha256": payload_sha256(dest / "trace.raw"),
        "deck_sha256": sha256((dest / "run.sp").read_bytes()).hexdigest(),
    }


def summarize(ref, rows):
    """Compare signed late minus early output times at fixed data and loading."""
    result = {}
    for i in TARGETS:

        def times(key, cell=str(i)):
            return rows[key]["cells"][cell]["rise_ps"]

        baseline = [abs(x) / 1000 for x in ref["rise_fs"]["drivers"][i]]
        residual = [abs(a - b) for a, b in zip(baseline, times("control0"), strict=True)]
        summary = {"max_replay_error_ps": round(max(residual), 3)}
        for mode in MODES[1:]:
            early, late = (times(mode + str(s)) for s in (-RANGE, RANGE))
            shifts = [round(b - a, 3) for a, b in zip(early, late, strict=True)]
            summary[mode] = {"delta_ps": shifts, "median_ps": round(median(shifts), 4)}
        result[str(i)] = summary
    return result


def run(base, folder, step):
    d = fixture.nominal()
    ref = json.loads(measure.path("base").read_bytes())
    if payload_sha256(base / "trace.raw") != ref["samples_sha256"]:
        raise ValueError("Expected baseline waveforms")
    t, v = read_raw(base / "trace.raw", 5800)
    rows = {}
    for mode in MODES:
        for delta in (0,) if mode == "control" else (-RANGE, RANGE):
            key = mode + str(delta)
            case, mapped = circuit(d, t, v, mode, delta, step)
            dest = folder / key
            fixture.dot.stage(case, dest)
            fixture.dot.simulate(dest)
            rows[key] = record(dest, ref)
            print(key, [r["rise_ps"] for r in rows[key]["cells"].values()], flush=True)
    return {
        "source_sha256": ref["samples_sha256"],
        "summary": summarize(ref, rows),
        "timestep_ps": step,
        "nearest": mapped,
        "cases": rows,
    }


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--base", type=Path, default=fixture.SCRATCH / "base")
    p.add_argument("--scratch", type=Path, default=fixture.SCRATCH / "replay")
    p.add_argument("--step", type=int, default=2)
    args = p.parse_args()
    result = run(args.base, args.scratch, args.step)
    (args.scratch / "replay.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
