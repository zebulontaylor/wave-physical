"""Meter the two boost branches separately from the complete cell's supply pin."""

import json
import re
import sys
from argparse import ArgumentParser
from bisect import bisect_left
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import itertools

from surfing.extracted.check import logic
from surfing.relay_trim import deck
from surfing.routed_tracking import local
from surfing.tile.measure import expected
from surfing.tile.trace import edges, events, payload_sha256, read_raw

MODES = ("original", "clamped", "removed")


def meter(key, source, drain):
    # The unloaded 1 ohm transresistance monitor reports amperes in a voltage channel.
    return [f"V{key} {source} {drain} 0", f"H{key} i{key} 0 V{key} 1", f".save v(i{key})"]


def instrument(lib, name, mode):
    """Leave PMOS precharge on fast and isolate the boost diffusion supply pins."""
    (block,) = re.findall(rf"^\.subckt {name} .*?^\.ends$", lib, re.MULTILINE | re.DOTALL)
    rows = block.splitlines()
    rows[0] = rows[0].replace(name, name + "_meter")
    ports = [] if mode == "removed" else ["yt", "yf"]
    for pin in ports:
        rows[0] += " supply_" + pin
    found = []
    for k, row in enumerate(rows):
        p = row.split()
        if row.startswith("M") and p[2] == "fast" and "nfet" in p[5]:
            (pin,) = {p[1], p[3]} - {"vdd"}
            if "w=0.8" not in p:
                raise ValueError(row)
            found.append(pin)
            p[p.index("vdd")] = "supply_" + pin
            if mode == "clamped":
                p[2] = "0"
            rows[k] = " ".join(p)
    if sorted(found) != sorted(ports):
        raise ValueError(found)
    return "\n".join(rows), ports


def circuit(d, t, v, mode):
    body, pins, aliases = local.boundary(d["deck"], v)
    lib = (
        deck.folded.shared((deck.HERE / "relay_and.spice").read_text())
        if mode == "removed"
        else d["cell_files"]["folded.spice"]
    )
    parts = [d["deck"].split("Vclk clk 0 ", 1)[0].rstrip()]
    for i, kind in local.TARGETS.items():
        (index,) = [k for k, line in enumerate(body) if line.startswith(f"Xg{i} ")]
        row = body[index].split()
        if row[-4:] != ["vdd", f"release{i}", f"boost{i}", kind + "_split"]:
            raise ValueError(row)
        cell, ports = instrument(lib, kind, mode)
        parts.append(cell)
        parts.extend(meter(f"cell{i}", "vdd", f"rail{i}"))
        for pin in ports:
            parts.extend(meter(f"{pin}{i}", f"rail{i}", f"supply_{pin}{i}"))
        parts.append(f".save v(t{i}) v(n{i}) v(f{i})")
        body[index] = " ".join(
            [*row[:-4], f"rail{i}", *(f"supply_{p}{i}" for p in ports), kind + "_meter"]
        )
    parts.extend(body)
    parts.extend(local.source(pin, t, v[pin]) for pin in pins)
    parts.extend(
        [
            ".control",
            "set num_threads=1",
            ".endc",
            f".tran 2p {d['source']['stop_ps']}p 0 2p",
            ".end",
        ]
    )
    return dict(d, deck="\n".join(parts) + "\n"), {
        "aliases": aliases,
        "pins": len(pins),
        "resistors": sum(line.startswith("R") for line in body),
        "capacitors": sum(line.startswith("C") for line in body),
    }


def metrics(d, t, v, baseline=False):
    result = {}
    truth = [expected(d["graph"], word) for word in d["source"]["words"]]
    for i in local.TARGETS:
        pair = [f"t{i}", f"n{i}"]
        tags = [word[i] for word in truth]
        marks = {pin: edges(t, v[pin], 0.9) for pin in pair}
        issue = logic(pair, tags, marks, v, t, 1.8)
        fast = edges(t, v[f"f{i}"], 0.9)
        result[str(i)] = row = {
            "pulses": events(pair, marks),
            "issue": issue,
            "peaks": {p: marks[p]["peak_v"] for p in pair},
            "fast": fast,
        }
        if baseline:
            continue
        # Place integration boundaries halfway through the measured low intervals.
        cuts = [
            0,
            *(
                bisect_left(t, (a + b) / 2)
                for a, b in zip(fast["fall_ps"][:-1], fast["rise_ps"][1:], strict=True)
            ),
            len(t) - 1,
        ]
        if len(cuts) != len(tags) + 1:
            raise ValueError("Timing wave count mismatch")
        energy = {}
        for key in ("cell", "yt", "yf"):
            pin = f"i{key}{i}"
            if pin in v:
                current = v[pin]
                energy[key] = [
                    round(
                        1800
                        * sum(
                            (t[k + 1] - t[k]) * (current[k] + current[k + 1]) / 2
                            for k in range(a, b)
                        ),
                        6,
                    )
                    for a, b in itertools.pairwise(cuts)
                ]
        row.update(energy_fj=energy, cut_ps=[round(t[j], 4) for j in cuts])
    return result


def run(original, scratch):
    d = deck.design("original", "standard", period=680)
    ref = json.loads((deck.HERE.parent / "folded_rc/evidence/routed_tt680.json").read_bytes())
    if (original / "run.sp").read_text() != d["deck"] or payload_sha256(
        original / "trace.raw"
    ) != ref["samples_sha256"]:
        raise ValueError("Unexpected folded dot input")
    stop = d["source"]["stop_ps"]
    t, v = read_raw(original / "trace.raw", stop)
    result = {
        "source_sha256": ref["samples_sha256"],
        "baseline": metrics(d, t, v, True),
        "cases": {},
    }
    for mode in MODES:
        case, info = circuit(d, t, v, mode)
        dest = scratch / f"meter_{mode}"
        deck.folded.stage(case, dest)
        deck.folded.simulate(dest)
        cells = metrics(case, *read_raw(dest / "trace.raw", stop))
        result["cases"][mode] = dict(
            info,
            cells=cells,
            samples_sha256=payload_sha256(dest / "trace.raw"),
            deck_sha256=sha256(case["deck"].encode()).hexdigest(),
        )
        print(mode, [sum(c["energy_fj"]["cell"]) / 6 for c in cells.values()], flush=True)
    return result


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("--scratch", type=Path, default=deck.DEFAULT)
    args = p.parse_args()
    result = run(args.source, args.scratch)
    (args.scratch / "current.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
