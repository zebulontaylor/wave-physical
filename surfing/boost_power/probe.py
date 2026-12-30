"""Compare both XOR3 layouts at fixed inputs, routed loads and local threshold shifts."""

from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from heapq import heappop, heappush
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.boost_power import loads, run
from surfing.extracted.check import logic
from surfing.lean_ocv.offsets import verify
from surfing.routed_tracking.local import source
from surfing.tile.measure import expected
from surfing.tile.trace import edges, events, payload_sha256, read_raw


def extremes(deck):
    pairs = loads.loads(deck)
    # Use the heaviest unmodified driver and the heaviest upgraded driver.
    return {
        name: pair for name, pair in (
            max(((key, v) for key, v in pairs.items() if (max(v) > loads.LIMIT_FF) == heavy),
                key=lambda item: max(item[1])) for heavy in (False, True)
        )
    }


def circuit(d, t, v):
    """Include receiving transistor gates and the full two output RC trees."""
    text = d["deck"]
    targets = extremes(text)
    graph = defaultdict(dict)
    lines = text.splitlines()
    for line in lines:
        if line.startswith("Rrc"):
            _, a, b, r = line.split()
            graph[a][b] = graph[b][a] = float(r)
    owners = {}
    todo = [(p + name[2:], name) for name in targets for p in "tn"]
    while todo:
        x, name = todo.pop()
        if x in owners:
            if owners[x] != name:
                raise ValueError(f"Short between target nets at {x}")
            continue
        owners[x] = name
        todo.extend((y, name) for y in graph[x])
    wires = set(owners)
    aliases, grounded = {}, {}

    def nearby(x):
        # Interior points on coupled nets use the closest saved node by resistance.
        seen = set()
        queue = [(0, x)]
        while queue:
            distance, name = heappop(queue)
            if name in v:
                if x != name:
                    aliases[x] = [name, round(distance, 6)]
                return name
            if name not in seen:
                seen.add(name)
                for neighbor, resistance in graph[name].items():
                    heappush(queue, (distance + resistance, neighbor))
        return "0"

    pins, body, receivers = set(), [], []
    for line in lines:
        parts = line.split()
        if line.startswith(("Rrc", "Crc")) and wires.intersection(parts[1:3]):
            for j in (1, 2):
                if parts[j] not in wires and parts[j] != "0":
                    original = parts[j]
                    parts[j] = nearby(parts[j])
                    if parts[j] == "0":
                        if not line.startswith("Crc"):
                            raise ValueError(line)
                        grounded[parts[0]] = [original, float(parts[3].removesuffix("f"))]
                    else:
                        pins.add(parts[j])
            body.append(" ".join(parts))
        if line.startswith("X") and wires.intersection(parts[1:-1]):
            pins.update(set(parts[1:-1]) - wires - {"vdd"})
            if parts[0] in targets:
                if parts[-1] != "sxor3":
                    raise ValueError(line)
                parts[-1] = "test_xor"
                body.append(f".save v({parts[-4]}) v({parts[-3]})")
            else:
                receivers.append(parts[0])
            body.append(" ".join(parts))
    info = dict(targets_ff=targets, receivers=receivers, aliases=aliases, voltage_sources=len(pins),
                grounded_aggressors_ff=grounded,
                capacitors=sum(s.startswith("Crc") for s in body),
                resistors=sum(s.startswith("Rrc") for s in body))
    parts = [text.split("Vclk clk 0 ", 1)[0].rstrip(), *body]
    parts.extend(source(p, t, v[p]) for p in sorted(pins))
    parts.extend([".control", "set num_threads=1", ".endc",
                  f".tran 2p {d['source']['stop_ps']}p 0 2p", ".end", ""])
    return dict(d, deck="\n".join(parts), wire_owners=owners), info


def rescale(d, targets, peak_ff):
    """Scale only wire capacitors. Preserve rail imbalance and the transistor loads."""
    owners = d["wire_owners"]
    lines = d["deck"].splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith("Crc"):
            cap, a, b, nominal = line.split()
            key, = {owners[pin] for pin in (a, b) if pin in owners}
            value = float(nominal.removesuffix("f")) * peak_ff / max(targets[key])
            lines[i] = f"{cap} {a} {b} {value:.10g}f\n"
    return dict(d, deck="".join(lines))


def variant(d, name, mv):
    model = d["cell_files"]["folded.spice"]
    if name == "sxor3_drive":
        model = run.folded.shared((run.HERE / "drive.spice").read_text())
    (cell,) = re.findall(rf"^\.subckt {name} .*?^\.ends$", model, re.M | re.S)
    rows = cell.splitlines()
    rows[0] = rows[0].replace(name, "test_xor")
    devices = [row.split()[0].lower() for row in rows
               if row.startswith("M") and re.fullmatch("[abc][tf]", row.split()[2])]
    targets = [row.split()[0].lower() for row in d["deck"].splitlines()
               if row.startswith("X") and row.endswith(" test_xor")]
    if len(set(devices)) != 10 or len(set(targets)) != 2:
        raise ValueError("Expected ten operand-driven evaluation devices")
    files = dict(d["cell_files"])
    files["folded.spice"] += "\n".join(rows) + "\n"
    offsets = {f"@m.{k}.{fet}[delvto]": mv / 1000 for k in targets for fet in devices}
    commands = "".join(f"alter {pin} = {delta}\nprint {pin}\n" for pin, delta in offsets.items())
    deck = d["deck"].replace(".endc\n", commands + ".endc\n")
    return dict(d, deck=deck, cell_files=files), offsets


def readings(d, targets, time, signals):
    truth = [expected(d["graph"], word) for word in d["source"]["words"]]
    rows = {}
    for target in targets:
        key = target[2:]
        pins = [p + key for p in "tn"]
        marks = {p: edges(time, signals[p], 0.9) for p in pins}
        failure = logic(pins, [w[int(key)] for w in truth], marks, signals, time, 1.8)
        rows[target] = dict(issue=failure, pulses=events(pins, marks),
                            peak_v={p: marks[p]["peak_v"] for p in pins})
    return rows


def incoming(root, mode):
    d = run.design("challenge", mode)
    src = root / f"{mode}_challenge"
    summary = json.loads((src / "summary.json").read_bytes())
    if (summary["samples_sha256"] != payload_sha256(src / "trace.raw")
            or (src / "run.sp").read_text() != d["deck"]
            or any((src / k).read_text() != val for k, val in d["cell_files"].items())):
        raise ValueError("Unexpected incoming dot run")
    t, v = read_raw(src / "trace.raw", d["source"]["stop_ps"])
    return d, t, v, summary["samples_sha256"]


def simulate(local, root, key, name, mv, targets):
    model, offsets = variant(local, name, mv)
    path = root / key
    run.folded.stage(model, path)
    run.folded.simulate(path)
    verify(offsets, (path / "run.log").read_text())
    time, values = read_raw(path / "trace.raw", model["source"]["stop_ps"])
    results = readings(model, targets, time, values)
    print(key, {k: r["issue"] for k, r in results.items()}, flush=True)
    return dict(
        readings=results, samples_sha256=payload_sha256(path / "trace.raw"),
        cells_sha256=run.folded.digest(path / "folded.spice"),
        deck_sha256=run.folded.digest(path / "run.sp"),
        verified_offsets=len(offsets), shift_mv=mv,
    )


def sweep(root, scaled=False):
    d, t, v, baseline = incoming(root, "weak")
    local, info = circuit(d, t, v)
    targets = info["targets_ff"]
    cases = {}
    if scaled:
        for ff in (loads.LIMIT_FF, 25, 30):
            key = f"scaled_{ff}"
            changed = rescale(local, targets, ff)
            cases[key] = simulate(changed, root, key, "sxor3", 25, targets)
            cases[key]["max_wire_ff"] = ff
        return dict(source_sha256=baseline, cases=cases)
    driven, t_drive, v_drive, upgraded = incoming(root, "drive")
    for name in ("sxor3", "sxor3_drive"):
        for mv in (0, -25, 25):
            key = f"{name}_{mv}"
            cases[key] = simulate(local, root, key, name, mv, targets)
    return dict(info, source_sha256=baseline, upgraded_sha256=upgraded,
                deck_sha256=sha256(local["deck"].encode()).hexdigest(),
                original=readings(d, targets, t, v),
                upgraded=readings(driven, targets, t_drive, v_drive), cases=cases)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--scaled", action="store_true", help="vary wire loads on the weak cell")
    args = parser.parse_args()
    os.nice(max(0, 15 - os.nice(0)))
    data = sweep(args.root, args.scaled)
    report = "scaled.json" if args.scaled else "probe.json"
    (args.root / report).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
