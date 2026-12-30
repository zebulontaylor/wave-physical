"""Collect complete paired measurements and timing-chain traces from the ngspice runs."""

import csv
from hashlib import sha256
from itertools import product
import json
import re

from match import ARITY, BUILD, CORNERS, HERE, HOPS, library, sweep
from majority import trials as majority_trials
from track import BITS, DEPTH, EXTRA_FF, PERIOD, TAPER_UM

FILES = (
    "match.py", "track.py", "noise.py", "majority.py", "collect.py",
    "sized.spice", "../characterize.py",
    "../dual.spice", "../../and.spice", "../../io/io.spice", "../../models.sha256",
    "../../pulses/chain.py", "../../pulses/chain.spice", "../../pulses/sizing.py",
    "../../sweep.py", "../../tile/shared.py", "../../tile/trace.py", "../../tree/tree.py",
)
FIELDS = ("family", "drive", "corner", "op", "fo", "pattern", "mode",
          "delay_ps", "width_ps", "quiet_peak", "reset_ps", "runt_v")
GROUPS = list(product(("base", "sized"), ("ideal", "live"), CORNERS))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read_case(corner, name, family, versions, *, folder=BUILD, devices=None, report=None):
    directory = folder / corner
    report = name if report is None else report
    devices = library(family == "sized") if devices is None else devices
    log = (directory / f"{name}.log").read_text()
    match = re.search(r"(ngspice-\S+) done", log)
    if not match or any(word in log.lower() for word in ("aborted", "warning", "error")):
        raise ValueError(f"check simulator diagnostics for {corner} {name}")
    versions.add(match[1])
    deck = directory / f"{name}.sp"
    if devices not in deck.read_text():
        raise ValueError(f"library changed since {deck}")
    data = json.loads((directory / f"{report}.json").read_text())
    return data, digest(deck)


def limits(rows):
    expected = {(op, str(fo), "".join(bits), mode) for op, arity in ARITY.items()
                for fo in (1, 2) for bits in product("01", repeat=arity)
                for mode in ("off", "on")}
    actual = {(r["op"], str(r["fo"]), r["pattern"], r["mode"]) for r in rows}
    if actual != expected or len(rows) != len(expected):
        raise ValueError("missing, extra or duplicate pattern")
    on = max(float(r["delay_ps"]) for r in rows if r["mode"] == "on")
    off = min(float(r["delay_ps"]) for r in rows if r["mode"] == "off")
    return dict(max_assisted_ps=on, min_unassisted_ps=off,
                min_width_ps=min(float(r["width_ps"]) for r in rows),
                max_wrong_fraction=max(float(r["quiet_peak"]) for r in rows),
                max_reset_ps=max(float(r["reset_ps"]) for r in rows),
                weak_events=sum(bool(r.get("runt_v")) for r in rows))


def main():
    versions = set()
    result = dict(model_revision=sweep.REV, source_sha256={f:digest(HERE/f) for f in FILES},
                  sink_offset_ps=HOPS, groups={}, tracks={}, noise={}, tx_extra_ff=EXTRA_FF,
                  bits=BITS, depth=DEPTH, probes={}, taper_width_um=TAPER_UM,
                  majority={})
    all_rows = []
    decks = sha256()
    for family, drive, corner in GROUPS:
        rows = []
        for op, fo in product(ARITY, (1, 2)):
            name = f"{family}_{drive}_{op}_{fo}"
            measurements, deck = read_case(corner, name, family, versions)
            decks.update(bytes.fromhex(deck))
            for row in measurements:
                if "runt_v" in row:
                    row["runt_v"] = json.dumps(row["runt_v"], sort_keys=True)
                rows.append(dict(family=family, drive=drive, corner=corner, **row))
        stats = limits(rows)
        result["groups"][f"{family}_{drive}_{corner}"] = stats
        print(family, drive, corner, stats)
        all_rows.extend(rows)
    for corner in CORNERS:
        track, deck = read_case(corner, "sized_track", "sized", versions)
        if track["deck_sha256"] != deck or track["period_ps"] != PERIOD[corner]:
            raise ValueError(f"recheck {corner} tracking circuit")
        result["tracks"][corner] = track
        probe, deck = read_case(corner, "sized_probe", "sized", versions)
        result["probes"][corner] = dict(deck_sha256=deck, **probe)
        for family in ("base", "sized"):
            trials, deck = read_case(corner, f"{family}_noise", family, versions)
            result["noise"][f"{family}_{corner}"] = dict(deck_sha256=deck, trials=trials)
    for name, corner, drive, devices, step in majority_trials():
        stem = f"sized_{drive}_smaj_2"
        rows, deck = read_case(corner, stem, "sized", versions, folder=BUILD/name,
                               devices=devices, report=drive)
        entry = dict(deck_sha256=deck, step_ps=step,
                     runts=[r for r in rows if "runt_v" in r])
        for mode in ("on", "off"):
            samples = {r["pattern"]: r["delay_ps"] for r in rows if r["mode"] == mode}
            if len(rows) != 16 or set(samples) != {f"{i:03b}" for i in range(8)}:
                raise ValueError(f"incomplete majority test in {stem}")
            entry[f"{mode}_ps"] = [samples[p] for p in sorted(samples)]
        result["majority"][f"{name}_{drive}_{corner}"] = entry
    if len(versions) != 1:
        raise ValueError(f"different simulator versions: {versions}")
    result["simulator"] = versions.pop()
    result["cell_decks_sha256"] = decks.hexdigest()
    path = BUILD / "cells.csv"
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(all_rows)
    result["cells_sha256"] = digest(path)
    (BUILD/"results.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")


if __name__ == "__main__":
    main()
