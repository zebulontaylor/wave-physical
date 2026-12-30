"""Exercise a pad-free dot with the extracted folded arithmetic cells."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing.compact_rc.dot import ROUTE, dot_design, stage, simulate, measure
from surfing.compact_wire.measure import common_reads, phases
from surfing.compact_wire.run import carry_words
from surfing.layout.deck import shared
from surfing.padfree.run import qualify, summary
from surfing.tile.run import graph, stimuli
from surfing.tile.trace import read_raw

BASE = ROUTE.parent/"dot4_padfree"
FAMILY = SURF/"cell_shrink"


def digest(file):
    return sha256(file.read_bytes()).hexdigest()


def projection(d):
    """Budget the registered boundary separately from the measured held-input core."""
    costs = json.loads((SURF/"area/powered.json").read_text())
    designs = costs["designs"]
    boundary = designs["registered"]["occupied_um2"]-designs["held"]["occupied_um2"]
    reference = costs["controls"]["pipe8"]
    rate_area = reference["period_ps"]*reference["occupied_um2"]
    a = d["annotation"]
    held = a.get("projected_cell_area_um2", a["cell_area_um2"])
    tile = held*(4 if d["name"] == "dot4" else 1) + boundary
    period = d["source"]["period_ps"]
    return dict(boundary_um2=round(boundary, 4), registered_tile_um2=round(tile, 4),
                pipe8_parity_period_ps=round(rate_area/tile, 3),
                pipe8_budget_left_um2=round(rate_area/period-tile, 4))


def arithmetic(d, preview):
    """Check the schematic, pin order and extracted models before any substitution."""
    reference = json.loads((SURF/"autocell/tight.json").read_text())
    manifest = FAMILY/"folded.json"
    cells = json.loads(manifest.read_text())
    if cells["schematic_sha256"] != reference["schematic_sha256"]:
        raise ValueError("arithmetic schematic changed")
    for name in ("folded.lef", "folded.spice"):
        if digest(FAMILY/name) != cells["sha256"][name]:
            raise ValueError(f"stale extracted cell file {name}")
    profile = "tight" if preview else "folded"
    a = d["annotation"]
    if a["profile"] != profile:
        raise ValueError("preview requires Tight routing, full replay requires folded routing")
    counts = Counter(g["op"] for g in d["graph"]["nodes"])
    if set(counts) != set(cells["cells"]):
        raise ValueError("wrong logic cell family")
    saved = 0
    for kind, n in counts.items():
        ref = reference["cells"][kind]
        test = cells["cells"][kind]
        if (test["ports"] != ref["ports"] or test["directions"] != ref["directions"]
                or test["access_drc_errors"] or test["drc_errors"] or not test["mos_graph_match"]
                or not test["gds_roundtrip_match"]):
            raise ValueError(f"unverified folded {kind}")
        saved += n*(ref["area_um2"]-test["area_um2"])
    a.update(folded_manifest_sha256=digest(manifest), preview=preview,
             arithmetic_savings_um2=round(saved, 4))
    model = shared((FAMILY/"folded.spice").read_text())
    if preview:
        if d["deck"].count('.include "tight.spice"') != 1:
            raise ValueError("missing source family")
        del d["cell_files"]["tight.spice"]
        d["cell_files"]["folded.spice"] = model
        d["deck"] = d["deck"].replace('.include "tight.spice"', '.include "folded.spice"')
        a["projected_cell_area_um2"] = round(a["cell_area_um2"]-saved, 4)
    if d["cell_files"]["folded.spice"] != model:
        raise ValueError("wrong arithmetic model")
    return d


def carry(d):
    """Hold the input timing fixed while exercising the ten-bit carry boundary."""
    words = carry_words()
    if d["name"] == "dot4":
        words = [(w & 0xffff) | (w >> 48) << 16 for w in words]
    return replace_words(d, words)


def replace_words(d, words):
    """Replace one held burst, retaining the launch spacing, input offset and drain time."""
    src = d["source"]
    words = list(words)
    inputs = 32 if d["name"] == "dot4" else 64
    if len(words) < 2 or any(type(w) is not int or not 0 <= w < 1 << inputs for w in words):
        raise ValueError(f"expected at least two unsigned {inputs}-bit words")
    period = src["period_ps"]

    def signals(values):
        roots = [src["rise_ps"] + j*period for j in range(len(values))]
        times = [r + d["data_offset_ps"] + period//5 for r in roots]
        clock = stimuli([], values, roots, period, d["supply_v"])
        data = stimuli(range(inputs), values, times, period, d["supply_v"])
        return "\n".join([*clock[:2], *data[2:]])

    old = signals(src["words"])
    step, stop = d["step_ps"], src["stop_ps"]
    new_stop = stop + (len(words)-len(src["words"]))*period
    tran = f".tran {step}p {stop}p 0 {step}p"
    if d["deck"].count(old) != 1 or d["deck"].count(tran) != 1:
        raise ValueError("unexpected clock, reset, data or simulation length")
    text = d["deck"].replace(old, signals(words))
    text = text.replace(tran, f".tran {step}p {new_stop}p 0 {step}p")
    return dict(d, deck=text, source=dict(src, words=words, stop_ps=new_stop))


def prepare(route, period=640, corner="tt", read=None, preview=False, stress=False, step=None):
    read = 3*period if read is None else read
    if read <= 20 or read % 10:
        raise ValueError("expected a read delay above 20 ps on a 10 ps grid")
    d = dot_design(route, period, 70, (), coupled=True, corner=corner, step=step)
    a = d["annotation"]
    copies = len(d["groups"])//32
    if ("Cpad" in d["deck"] or a["generated_masters"] != 387*copies or
            a["instances"] != 387*copies or not a["coupling_caps"] or
            any(m.startswith("pad") for m in d["generated"]["masters"].values())):
        raise ValueError("expected a complete pad-free coupled route")
    d = arithmetic(d, preview)
    if stress:
        d = carry(d)
    d["carry_read_ps"] = read
    return d


def aperture(d, dest, alternate):
    """Check an independent guarded phase and isolate the Q bits limiting capture."""
    if alternate <= 20 or alternate % 10:
        raise ValueError("use a separate read phase on a 10 ps grid")
    src = d["source"]
    time, signals = read_raw(dest/"trace.raw", src["stop_ps"])
    expected = [graph.reference(d["name"], w) for w in src["words"]]
    roots = [src["rise_ps"] + i*src["period_ps"] for i in range(len(expected))]
    bits = {}
    for i, pin in enumerate(d["pins"]["q"]):
        values = [word >> i & 1 for word in expected]
        bands = common_reads(time, signals, [pin], values, roots, d["supply_v"])
        bits[pin] = [[round(t, 3) for t in band] for band in bands]
    trials, good, common = phases(dict(d, carry_read_ps=alternate), time, signals, roots)
    selected = {alternate-20, alternate, alternate+20}
    guarded = selected <= set(good) and any(a <= min(selected) and max(selected) <= b
                                            for a, b in common)
    return dict(per_bit_q_bands_ps=bits, alternate_read_ps=alternate, alternate_guarded=guarded,
                alternate_trials=[dict(delay_ps=t["delay_ps"], bad_bits=t["bad_bits"],
                                       failure=t.get("failure"))
                                  for t in trials if t["delay_ps"] in selected])


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--route", type=Path, default=BASE)
    p.add_argument("--preview", action="store_true")
    p.add_argument("--period", type=int, default=640)
    p.add_argument("--corner", choices=("tt","ff","ss"), default="tt")
    p.add_argument("--read", type=int)
    p.add_argument("--alternate", type=int, help="also check this read phase without changing the verdict")
    p.add_argument("--step", type=int)
    burst = p.add_mutually_exclusive_group()
    burst.add_argument("--stress", action="store_true")
    burst.add_argument("--challenge", action="store_true", help="use the disjoint eight-word burst")
    p.add_argument("--measure-only", action="store_true")
    args = p.parse_args()
    os.nice(12)
    d = prepare(args.route, args.period, args.corner, args.read, args.preview, args.stress, args.step)
    if args.challenge:
        from surfing.rc_crosscheck import challenge
        if (args.period != challenge.PERIOD or args.read != challenge.READ or args.alternate
                or args.corner != "tt" or args.preview):
            p.error("the challenge uses the rerouted TT circuit at 680 ps and a 2,000 ps read")
        d = replace_words(d, challenge.words() if d["name"] == "dot4" else challenge.tile_words())
    if not args.measure_only:
        stage(d, args.dest)
        print(args.dest, d["annotation"], flush=True)
        simulate(args.dest)
    r = measure(d, args.dest)
    if args.challenge:
        # Only the original bursts start with zero and all ones.
        r.pop("tx_peaks")
    r["fixed_read_ps"] = r.pop("carry_read_ps")
    qualify(r)
    short = summary(r)
    short["launch"] = r["launch"]
    short["stress"] = args.stress
    short["area_projection"] = projection(d)
    if args.alternate is not None:
        short.update(aperture(d, args.dest, args.alternate))
    for name, item in (("results",r), ("summary",short)):
        (args.dest/f"{name}.json").write_text(json.dumps(item, indent=2, allow_nan=False)+"\n")
    print(r["verdict"], r["errors"], r["common_q_bands_ps"], r["energy_per_launch_pj"])
    return int(r["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
