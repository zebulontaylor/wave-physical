"""Substitute extracted cells at the existing folded route's signal pins."""

import json
import re
import sys
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.folded_rc import run as folded
from surfing.routed_tracking.fixture import clamp
from surfing.tile.trace import edges, events, payload_sha256, read_raw

ROUTE = folded.BASE.parent / "dot4_folded"
DEFAULT = Path("/dev/shm/wavepipe_relay_trim")
KINDS = {
    "all": ("sbuf", "sand", "smaj"),
    "relay_and": ("sbuf", "sand"),
    "relay": ("sbuf",),
    "original": (),
}
INPUTS = {"standard": False, "carry": True}


def library(clamped):
    """Apply the same pin convention for both controls and fresh layouts."""
    model = folded.FAMILY / "folded.spice" if clamped else HERE / "trimmed.spice"
    data = folded.shared(model.read_text())
    bodies = []
    for name in KINDS["all"]:
        (cell,) = re.findall(rf"^\.subckt {name} .*?^\.ends$", data, re.MULTILINE | re.DOTALL)
        if clamped:
            cell = clamp(cell).rstrip().replace(name + "_clamp", name + "_alt")
        else:
            cell = cell.replace(".subckt " + name + " ", ".subckt " + name + "_alt ")
        bodies.append(cell + "\n")
    return "".join(bodies)


def choose(graph, mode):
    return [n for n in graph["nodes"] if n["op"] in KINDS[mode]]


def cost(mode, nodes):
    ref = json.loads((folded.FAMILY / "folded.json").read_bytes())["cells"]
    alt = json.loads((HERE / "trimmed.json").read_bytes())["cells"]
    counts = Counter(n["op"] for n in nodes)
    if mode == "clamped":
        alt = ref

    def saved(key):
        return sum(count * (ref[name][key] - alt[name][key]) for name, count in counts.items())

    return {
        "counts": counts,
        "devices_saved": saved("drawn_fets"),
        "area_saved_um2": round(saved("area_um2"), 4),
    }


def design(mode, burst, clamped=False, period=640, words=None):
    d = folded.prepare(
        ROUTE, period=period, read=1960 if period == 680 else 1920, stress=INPUTS[burst]
    )
    if words is not None:
        if burst != "standard":
            raise ValueError("Use a single input sequence")
        d = folded.replace_words(d, words)
    nodes = choose(d["graph"], mode)
    if not nodes:
        if mode != "original" or clamped:
            raise ValueError(mode)
        return d
    if d["annotation"]["profile"] != "folded" or d["name"] != "dot4":
        raise ValueError("Expected a routed single dot")
    models = library(clamped)
    d["cell_files"]["alt.spice"] = models
    text = d["deck"].replace(
        '.include "folded.spice"', '.include "folded.spice"\n.include "alt.spice"'
    )
    for n in nodes:
        text, count = re.subn(
            rf"^Xg{n['id']} .* {n['op']}$", r"\g<0>_alt", text, flags=re.MULTILINE
        )
        if count != 1:
            raise ValueError(n)
    original_area = d["annotation"]["cell_area_um2"]
    delta = cost("clamped" if clamped else "trimmed", nodes)
    d["annotation"].update(
        inherited_wires=True,
        clamped=clamped,
        mode=mode,
        substitution=delta,
        projected_cell_area_um2=round(original_area - delta["area_saved_um2"], 4),
        original_deck_sha256=sha256(d["deck"].encode()).hexdigest(),
    )
    d["deck"] = text
    return d


def case_id(mode, burst, clamped, period=640):
    return mode + ("_clamped" if clamped else "") + "_" + burst + ("_680" if period == 680 else "")


def witness(folder, summary):
    """Measure carry arrivals and the two transitions where 511 must become 512."""
    path = folder / "trace.raw"
    if payload_sha256(path) != summary["samples_sha256"]:
        raise ValueError("Unexpected sampled voltages")
    src = summary["source"]
    t, v = read_raw(path, src["stop_ps"])
    chain = {f"g{n}": (f"t{n}", f"n{n}") for n in (275, 288, 300, 305)}
    chain["rx8"] = ("pin_xrx8_one", "pin_xrx8_zero")
    marks = {pin: edges(t, v[pin], 0.9) for pins in chain.values() for pin in pins}
    minima = []
    for j in (3, 5):
        stamp = src["rise_ps"] + j * src["period_ps"] + summary["fixed_read_ps"]
        minima.append(
            round(min(x for dt, x in zip(t, v["q8"], strict=True) if abs(dt - stamp) <= 20), 5)
        )
    return {
        "pair_events_ps": {k: events(p, marks) for k, p in chain.items()},
        "reset": marks["pin_xrx8_zero"],
        "q8": edges(t, v["q8"], 0.9),
        "q8_min_read_v": minima,
    }


def read_checks(d, folder):
    """Retain both the early budget and the 2000 ps cross-extractor read."""
    report = folded.aperture(d, folder, 1950)
    later = folded.aperture(d, folder, 2000)
    if report["per_bit_q_bands_ps"] != later.pop("per_bit_q_bands_ps"):
        raise ValueError("Changing the read phase must preserve every bit's valid band")
    report["cross_extractor"] = {k.removeprefix("alternate_"): v for k, v in later.items()}
    return report


def run(mode, burst, clamped, scratch, measure_only=False, period=640):
    d = design(mode, burst, clamped, period)
    name = case_id(mode, burst, clamped, period)
    folder = scratch / name
    if not measure_only:
        folded.stage(d, folder)
        print("Starting", name, flush=True)
        folded.simulate(folder)
    r = folded.measure(d, folder)
    r["fixed_read_ps"] = r.pop("carry_read_ps")
    folded.qualify(r)
    short = folded.summary(r)
    short["case"] = name
    short["area_projection"] = folded.projection(d)
    if burst == "carry":
        short["bit8"] = witness(folder, short)
    if period == 680:
        short.update(read_checks(d, folder))
    (folder / "results.json").write_text(json.dumps(r, indent=2, allow_nan=False) + "\n")
    (folder / "summary.json").write_text(json.dumps(short, indent=2, allow_nan=False) + "\n")
    print(name, r["verdict"], r["errors"], r["common_q_bands_ps"], flush=True)
    return r


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=KINDS)
    p.add_argument("bursts", choices=INPUTS, nargs="+")
    p.add_argument("--scratch", type=Path, default=DEFAULT)
    p.add_argument("--period", type=int, choices=(640, 680), default=640)
    p.add_argument("--clamp", action="store_true")
    p.add_argument("--measure-only", action="store_true")
    args = p.parse_args()
    for burst in args.bursts:
        run(args.mode, burst, args.clamp, args.scratch, args.measure_only, args.period)
