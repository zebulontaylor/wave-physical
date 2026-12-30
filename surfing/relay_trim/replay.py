"""Exercise the three serial carry cells at fixed incoming waveforms and RC loads."""

import json
import sys
from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from heapq import heappop, heappush
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.extracted.check import logic, reads
from surfing.relay_trim import deck
from surfing.routed_tracking.local import source
from surfing.tile.measure import expected
from surfing.tile.trace import edges, events, payload_sha256, read_raw

CHAIN = (275, 288, 300)
TARGETS = (*CHAIN, 305)
MODES = ("trimmed", "clamped", "restored")


def isolate(d, samples, mode):
    """Solve the carry, final parity and bit 8 storage in a single connected deck."""
    text = d["deck"]
    raw = text.splitlines()
    graph = defaultdict(dict)
    for line in raw:
        if line.startswith("Rrc"):
            _, a, b, r = line.split()
            graph[a][b] = graph[b][a] = float(r)
    nets = set()
    todo = {"q8", *(f"{p}{i}" for p in "tn" for i in TARGETS)}
    while todo:
        node = todo.pop()
        nets.add(node)
        todo.update(graph[node].keys() - nets)
    pins = set()
    aliases = {}

    def nearest(x):
        # Unrecorded aggressor trunk nodes use the closest recorded voltage
        # on the same net, in path resistance.
        queue = [(0, x)]
        seen = set()
        while queue:
            cost, p = heappop(queue)
            if p in samples:
                if x != p:
                    aliases[x] = [p, round(cost, 6)]
                return p
            if p not in seen:
                seen.add(p)
                for q, r in graph[p].items():
                    heappush(queue, (cost + r, q))
        raise ValueError(x)

    body = []
    masters = {}
    for line in raw:
        parts = line.split()
        if line.startswith(("Rrc", "Crc", "Cq8 ")) and nets.intersection(parts[1:3]):
            for k in (1, 2):
                if parts[k] not in nets and parts[k] != "0":
                    parts[k] = nearest(parts[k])
                    pins.add(parts[k])
            body.append(" ".join(parts))
        if line.startswith("X") and nets.intersection(parts[1:-1]):
            if parts[0] in {f"Xg{i}" for i in CHAIN}:
                if parts[-1] != "smaj_alt":
                    raise ValueError(line)
                parts[-1] = {"trimmed": "smaj_alt", "clamped": "smaj_clamp", "restored": "smaj"}[
                    mode
                ]
            masters[parts[0]] = parts[-1]
            pins.update(set(parts[1:-1]) - nets - {"vdd"})
            body.append(" ".join(parts))
    if set(masters) != {f"Xg{i}" for i in (*TARGETS, 289, 301, 304)} | {"Xrx8"}:
        raise ValueError(masters)
    return (
        body,
        pins,
        {
            "masters": masters,
            "aliases": aliases,
            "ports": len(pins),
            "resistors": sum(line.startswith("R") for line in body),
            "capacitors": sum(line.startswith("C") for line in body),
        },
    )


def replay(d, t, v, mode):
    body, pins, detail = isolate(d, v, mode)
    head = d["deck"].split("Vclk clk 0 ", 1)[0]
    master = d["cell_files"]["folded.spice"].split(".subckt smaj ", 1)[1].split(".ends", 1)[0]
    parts = [head.rstrip(), deck.clamp(".subckt smaj " + master + ".ends").rstrip(), *body]
    parts.extend(source(pin, t, v[pin]) for pin in sorted(pins))
    for i in TARGETS:
        parts.append(f".save v(t{i}) v(n{i})")
    parts.extend(
        [
            ".save v(pin_xrx8_zero) v(pin_xrx8_one) v(q8)",
            ".control",
            "set num_threads=1",
            ".endc",
            f".tran 2p {d['source']['stop_ps']}p 0 2p",
            ".end",
        ]
    )
    return dict(d, deck="\n".join(parts) + "\n"), detail


def metrics(d, t, v):
    """Keep every selected pulse, the Q8 edges and the observed 10/90% reads."""
    src = d["source"]
    truth = [expected(d["graph"], w) for w in src["words"]]
    roots = [src["rise_ps"] + j * src["period_ps"] for j in range(len(truth))]
    pairs = {f"g{i}": [f"t{i}", f"n{i}"] for i in TARGETS}
    pairs["rx8"] = ["pin_xrx8_one", "pin_xrx8_zero"]
    traces = {p: edges(t, v[p], 0.9) for group in pairs.values() for p in group}
    probes = {}
    for label, pair in pairs.items():
        i = int(label[1:]) if label != "rx8" else 305
        issue = logic(pair, [q[i] for q in truth], traces, v, t, 1.8)
        probes[label] = {
            "issue": issue,
            "ordered": events(pair, traces),
            "peaks_v": {p: traces[p]["peak_v"] for p in pair},
        }
    q = edges(t, v["q8"], 0.9)
    samples = []
    for delay in (d["carry_read_ps"] - 20, d["carry_read_ps"], d["carry_read_ps"] + 20):
        rows = reads(t, v, ["q8"], [r + delay for r in roots], [word[305] for word in truth], 1.8)
        samples.append(
            {"delay_ps": delay, "bad_bits": sum(x["bad_bits"] for x in rows), "values": rows}
        )
    return {"probes": probes, "q8": q, "reads": samples}


def run(folder, period):
    d = deck.design("all", "carry", period=period)
    src = folder / deck.case_id("all", "carry", False, period)
    if (src / "run.sp").read_text() != d["deck"]:
        raise ValueError("Unexpected incoming deck")
    for name, model in d["cell_files"].items():
        if (src / name).read_text() != model:
            raise ValueError(f"Unexpected input model {name}")
    source_hash = payload_sha256(src / "trace.raw")
    if json.loads((src / "summary.json").read_bytes())["samples_sha256"] != source_hash:
        raise ValueError("Measure the incoming trace first")
    t, v = read_raw(src / "trace.raw", d["source"]["stop_ps"])
    result = {"full": metrics(d, t, v), "source_sha256": source_hash, "cases": {}}
    for mode in MODES:
        case, info = replay(d, t, v, mode)
        dest = folder / f"replay_{period}_{mode}"
        deck.folded.stage(case, dest)
        deck.folded.simulate(dest)
        measured = metrics(case, *read_raw(dest / "trace.raw", case["source"]["stop_ps"]))
        measured.update(
            info,
            samples_sha256=payload_sha256(dest / "trace.raw"),
            deck_sha256=sha256(case["deck"].encode()).hexdigest(),
        )
        result["cases"][mode] = measured
        print(mode, measured["probes"]["rx8"]["issue"], measured["q8"], flush=True)
    return result


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--scratch", type=Path, default=deck.DEFAULT)
    p.add_argument("--period", type=int, choices=(640, 680), default=640)
    args = p.parse_args()
    result = run(args.scratch, args.period)
    (args.scratch / f"replay_{args.period}.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n"
    )
