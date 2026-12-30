"""Compare early and late additions after equal nominal predecessor sequences."""

import argparse
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from surfing.arithmetic import add2
from surfing.tile.trace import payload_sha256


BUILD = add2.BUILD.parent / "review"
PAIR = (2, 5)
CARDS = ("models.sha256", "and.spice", "cells/dual.spice", "pulses/chain.spice")


def card_hashes():
    return {card: sha256((add2.SURF / card).read_bytes()).hexdigest() for card in CARDS}


def arguments(corner, assisted):
    period, offset, _ = add2.LINKS[corner]
    name = f"review_{corner}_links_{int(assisted)}"
    return dict(add2.SETTINGS[corner], corner=corner, name=name, period=period, links=7,
                tap_options={"wn": 1.4}, shifts=[0, 0, -offset, 0, 0, offset, 0],
                words=[7]*7, shared=True, assisted=assisted)


def separation(rises, period):
    """Subtract the three elapsed root periods without wrapping the residual."""
    early, late = PAIR
    return [round(b-a-(late-early)*period, 4)
            for a, b in zip(rises[early], rises[late], strict=True)]


def inspect(args):
    name, corner = args["name"], args["corner"]
    deck, end = add2.deck(**args)
    body = (BUILD / f"{name}.sp").read_text()
    # A run may reuse the arithmetic model directory. Normalize only this path
    # after verifying the included devices byte for byte.
    alias = f"../arithmetic/{corner}/"
    directory = alias if f'"{alias}' in body else corner
    with TemporaryDirectory(dir=BUILD) as tmp:
        add2.stage(tmp, corner)
        for card in ("models.spice", "and.spice"):
            if (BUILD / directory / card).read_bytes() != (Path(tmp) / card).read_bytes():
                raise ValueError(f"{name}: different shared {card}")
    body = body.replace(f'"{alias}', f'"{corner}/')
    log = (BUILD / f"{name}.log").read_text().lower()
    if deck != body or any(word in log for word in ("error", "warning", "aborted")):
        raise ValueError(f"check deck and log for {name}")
    raw = BUILD / f"{name}.raw"
    time, signals = add2.read_raw(raw, end)
    trace = add2.trace(args, time, signals)
    checked = add2.measure(trace, time, signals)
    vectors = add2.vectors(trace)
    rises = [w["rise_ps"] for w in vectors["outputs"]]
    inputs = [w["rise_ps"] for w in vectors["inputs"]]
    return dict(deck_sha256=trace["deck_sha256"], samples_sha256=payload_sha256(raw),
                ngspice=re.search(r"(ngspice-\S+) done", log)[1], input_rise_ps=inputs,
                rise_ps=rises, outputs=checked["output_words"],
                change_ps=separation(rises, args["period"]), window_ps=checked["window_ps"],
                min_peak_v=checked["min_active_peak_v"], max_inactive_v=checked["max_inactive_v"])


def check(report):
    if report["cards"] != card_hashes() or report["model_revision"] != add2.sweep.REV:
        raise ValueError("device or cell definitions changed")
    if set(report["runs"]) != set(add2.PVT):
        raise ValueError("incomplete corner set")
    for corner, pair in report["runs"].items():
        if set(pair) != {"on", "off"}:
            raise ValueError("missing control")
        vdd = add2.PVT[corner][0]
        for mode, data in pair.items():
            args = arguments(corner, mode == "on")
            deck, end = add2.deck(**args)
            launches = [500 + args["delay"] + i*args["period"] + shift
                        for i, shift in enumerate(args["shifts"])]
            rises = data["rise_ps"]
            if (data["deck_sha256"] != sha256(deck.encode()).hexdigest()
                    or data["input_rise_ps"] != [[stamp]*4 for stamp in launches]
                    or data["outputs"] != [4]*len(launches)
                    or len(rises) != len(args["words"]) or any(len(r) != 3 for r in rises)
                    or not all(launch < min(row) <= max(row) < end
                               for row, launch in zip(rises, launches, strict=True))
                    or not all(isfinite(t) for row in rises for t in row)
                    or data["change_ps"] != separation(rises, args["period"])
                    or not (data["min_peak_v"] >= .9*vdd and data["max_inactive_v"] <= .3*vdd)
                    or not re.fullmatch("[a-f0-9]{64}", data["samples_sha256"])):
                raise ValueError(f"invalid {corner} {mode} measurement")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--simulate", action="store_true", help="run all six decks serially")
    group.add_argument("--collect", action="store_true", help="recheck existing raw traces")
    args = parser.parse_args()
    if args.simulate or args.collect:
        add2.sweep.fetch_models()
        report = dict(model_revision=add2.sweep.REV, cards=card_hashes(), runs={})
        for corner in add2.PVT:
            report["runs"][corner] = {}
            for mode in ("on", "off"):
                config = arguments(corner, mode == "on")
                if args.simulate:
                    add2.simulate(work=BUILD, **config)
                report["runs"][corner][mode] = inspect(config)
        check(report)
        add2.write_json(BUILD / "adder.json", report)
    else:
        report = json.loads((HERE / "adder.json").read_text())
        check(report)
    for name, modes in report["runs"].items():
        print(name, "output shifts in ps", {k: v["change_ps"] for k, v in modes.items()})


if __name__ == "__main__":
    main()
