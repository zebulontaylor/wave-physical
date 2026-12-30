"""Check the mapped design and routed evidence before reporting area or packaging replay inputs."""

from collections import Counter
import json
from math import fsum, isclose, isfinite
from pathlib import Path
import shutil
import tarfile
from tempfile import TemporaryDirectory

from . import map as mapper, route
from ..wires.report import digest


MAPPING = ("design.json", "mapped.v")
AUDIT = ("design.json", "cells.tsv", "pins.tsv", "layout.tsv", "design.spef")
DERIVED = ("placement.json", "nets.json", "rc.json")
PULSE = ("fast.lef", "fast.lib", "pulse_relay.spice")


def _read(path):
    return json.loads(path.read_text())


def _mapping(variant, summary):
    design = _read(variant / "design.json")
    hashes = summary["sha256"]
    for name in MAPPING:
        if digest(variant / name) != hashes.get(name):
            raise ValueError(f"Mapping changed since routing: {name}")
    if design["sha256"].get("mapped.v") != hashes["mapped.v"]:
        raise ValueError("Wrong mapped netlist hash")
    if design["sha256"][mapper.TT] != summary["platform_sha256"].get(mapper.TT):
        raise ValueError("Mapping and route used different TT libraries")
    controls = design["phases"] + design.get("evaluates", [])
    expected = mapper.verilog("dot4_sr", design["inputs"] + controls,
                              design["outputs"], design["cells"])
    if (variant / "mapped.v").read_bytes() != expected.encode():
        raise ValueError("Netlist differs from design.json")
    if (variant / "balance.json").exists():
        balance = _read(variant / "balance.json")
        if balance["mapped_sha256"] != hashes["mapped.v"]:
            raise ValueError("Stale balance report")
        delays = Counter(c["type"] for c in design["cells"] if c["type"] in mapper.DELAYS)
        edits = Counter()
        for edit in balance["edits"]:
            edits[edit["cell"].removeprefix(mapper.PREFIX)] += edit["count"]
        if edits != delays:
            raise ValueError("Balance report disagrees with delay cells")
    return design


def _audit(folder, summary, pulse):
    hashes = summary["sha256"]
    required = set(MAPPING + AUDIT + DERIVED + ("route.log",))
    if pulse:
        required.update(PULSE)
    for name in required:
        if not (folder / name).is_file() or name not in hashes:
            raise ValueError(f"Missing route evidence: {name}")
    for path in folder.iterdir():
        if path.is_file() and path.name in hashes and digest(path) != hashes[path.name]:
            raise ValueError(f"Changed route evidence: {path.name}")
    if "ROUTE routed=1 drc=0 antenna=0" not in (folder / "route.log").read_text().splitlines():
        raise ValueError("Missing clean route result")

    # Replay the router's pin, extraction, placement and filler checks without
    # overwriting the saved evidence. The archive omits the OpenROAD database.
    with TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        for name in AUDIT:
            shutil.copyfile(folder / name, scratch / name)
        checked = route.audit(scratch)
        for name in DERIVED:
            if _read(scratch / name) != _read(folder / name):
                raise ValueError(f"Route audit disagrees with {name}")
    for key, value in checked.items():
        if summary.get(key) != value:
            raise ValueError(f"Route summary disagrees with {key}")
    if summary["routed"] is not True or summary["drc"] or summary["antennas"]:
        raise ValueError("Expected a clean route")
    if not (0 < summary["cell_area_um2"] <= summary["occupied_area_um2"]
            <= summary["core_area_um2"] <= summary["die_area_um2"]
            and isfinite(summary["die_area_um2"])):
        raise ValueError("Invalid core or occupied area")


def inventory(variant: Path):
    """Return the checked route summary and the pre-filler cell counts and areas."""
    folder = variant / "route"
    summary = _read(folder / "summary.json")
    design = _mapping(variant, summary)
    pulse = "evaluates" in design
    cells = {c["name"]: c for c in design["cells"]}
    if len(cells) != len(design["cells"]):
        raise ValueError("Duplicate mapped instance")
    boundary = mapper.RELAY if pulse else mapper.LATCH
    if not any(c["type"] == boundary for c in cells.values()):
        raise ValueError(f"Missing {boundary} bank")
    _audit(folder, summary, pulse)
    bank = "pulse" if pulse else "latches"
    areas = {name: [] for name in ("logic", "clock", bank, "padding")}
    groups = {kind: "logic" for kind in mapper.DATA_LOGIC}
    groups.update({kind: "padding" for kind in mapper.DELAYS})
    groups[mapper.BUFFER] = "clock"
    groups[boundary] = bank
    for name, box in _read(folder / "placement.json").items():
        kind = cells[name]["type"]
        if kind not in groups or not (box["width_um"] > 0 and box["height_um"] > 0):
            raise ValueError(f"Invalid cell or dimensions for {name}")
        areas[groups[kind]].append(box["width_um"] * box["height_um"])
    parts = {key: dict(cells=len(values), area_um2=fsum(values)) for key, values in areas.items()}
    if not isclose(fsum(p["area_um2"] for p in parts.values()), summary["cell_area_um2"],
                   rel_tol=1e-12):
        raise ValueError("Placement area disagrees with route summary")
    return summary, parts


def bundle(variant: Path, destination: Path):
    """Package a replayable variant with stable member names, order and metadata."""
    summary, parts = inventory(variant)
    names = set(MAPPING)
    for name in ("balance.json", "source.v", "small.lib", "synth.ys", "proof.ys",
                 "collapsed.v", "cec.log", "original.v", "products.v", "reference.ys",
                 "weights.log", "products.log"):
        if (variant / name).is_file():
            names.add(name)
    names.update(path.name for path in variant.glob("stage[0-9]*.v"))
    routed = set(MAPPING + AUDIT + DERIVED + ("summary.json", "route.log"))
    if "pulse" in parts:
        routed.update(PULSE)
    for name in ("route.tcl", "design.def", "antenna.rpt", "drc.rpt", "VDD.rpt", "VSS.rpt"):
        if name in summary["sha256"] and (variant / "route" / name).is_file():
            routed.add(name)
    names.update(f"route/{name}" for name in routed)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(destination, "x:xz") as archive:
        for name in sorted(names):
            path = variant / name
            member = tarfile.TarInfo(name)
            member.size = path.stat().st_size
            member.mode = 0o644
            with path.open("rb") as stream:
                archive.addfile(member, stream)
    return destination
