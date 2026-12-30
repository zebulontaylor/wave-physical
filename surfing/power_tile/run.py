"""Apply regenerated logic cells to a registered dot or tile on inherited coupled wires."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from surfing.boost_power import loads
from surfing.layout.deck import shared
from surfing.matched_power import energy
from . import measure
from surfing.readout import registered

HERE = Path(__file__).resolve().parent
LOGIC = HERE.parent / "autocell"
WEAK = HERE.parent / "boost_power"
ROUTES = {"dot": "dot4_reg", "tile": "tile_reg"}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def library(folder, name):
    """Check extracted models against the cell manifests and the actual SPICE port order."""
    report = registered.read(folder / f"{name}.json")
    for file, h in report["sha256"].items():
        if digest(folder / file) != h:
            raise ValueError(f"changed {file}")
    text = (folder / f"{name}.spice").read_text()
    ports = {row.split()[1]: row.split()[2:] for row in text.splitlines() if row.startswith(".subckt ")}
    cells = report["cells"]
    if set(ports) != set(cells):
        raise ValueError(f"different arithmetic master set in {name}")
    for k, cell in cells.items():
        if (
            ports[k] != cell["ports"]
            or cell["drc_errors"]
            or cell["access_drc_errors"]
            or not cell["mos_graph_match"]
            or not cell["gds_roundtrip_match"]
        ):
            raise ValueError(f"invalid extracted cell {name}.{k}")
    return cells, shared(text)


def check_cells():
    base, tight = library(LOGIC, "tight")
    weak, model = library(WEAK, "weak")
    drive, large = library(WEAK, "drive")
    if weak.keys() != base.keys() or set(drive) != {"sxor3_drive"}:
        raise ValueError("different master coverage")
    for k, cell in (weak | drive).items():
        ref = base[k.removesuffix("_drive")]
        if any(cell[x] != ref[x] for x in ("ports", "directions", "height_um")):
            raise ValueError(f"incompatible pin convention on {k}")
    return base, weak | drive, tight, model, large


def transform(d, route):
    base, alt, tight, model, large = check_cells()
    original = d["deck"]
    files = d["cell_files"].copy()
    if files.pop("tight.spice") != tight or original.count('.include "tight.spice"') != 1:
        raise ValueError("expected registered Tight arithmetic")
    edited, plan = loads.select(original)
    mapped = loads.loads(original)
    projected = loads.route_plan(route)
    if set(k.lower() for k in plan["selected_ff"]) != set(projected["selected_ff"]):
        raise ValueError("explicit capacitor and RC-table selections differ")
    files.update({"weak.spice": model, "drive.spice": large})
    net = edited.replace('.include "tight.spice"', '.include "weak.spice"\n.include "drive.spice"')
    masters = Counter(line.split()[-1] for line in net.splitlines() if re.match(r"^Xg\d+ ", line))
    if sum(masters.values()) != len(d["graph"]["nodes"]) or masters["sxor3_drive"] != len(
        plan["selected_ff"]
    ):
        raise ValueError("wrong number of replacements")
    area = sum(
        n * (alt[name]["area_um2"] - base[name.removesuffix("_drive")]["area_um2"])
        for name, n in masters.items()
    )
    annotation = dict(
        d["annotation"],
        transfer=dict(
            inherited_wires=True,
            source_deck_sha256=sha256(original.encode()).hexdigest(),
            libraries={
                p.stem: digest(p)
                for p in (LOGIC / "tight.json", WEAK / "weak.json", WEAK / "drive.json")
            },
            selection=plan,
            xor3_load_ff=mapped,
            masters=masters,
            projected_area_um2=round(d["annotation"]["cell_area_um2"] + area, 4),
        ),
    )
    return dict(d, deck=net, cell_files=files, annotation=annotation)


def design(block="tile", period=624, high=303, phase=-135, stress=False):
    route = registered.physical.BUILD / ROUTES[block]
    return transform(registered.circuit(route, period, high, phase, stress=stress), route)


def frozen(setting_from):
    """Transfer only the measured dot's timing bounds to the wider tile."""
    report = registered.read(setting_from / "results.json")
    dot = design("dot")
    if (
        report["source"] != dot["source"]
        or report["annotation"] != dot["annotation"]
        or report["deck_sha256"] != sha256(dot["deck"].encode()).hexdigest()
        or report["samples_sha256"] != registered.trace.payload_sha256(setting_from / "trace.raw")
    ):
        raise ValueError("expected the matching 624 ps registered pilot")
    projection = measure.propose(report["projection"]["transition_bounds"])
    if not projection["proposed"] or projection != report["projection"]:
        raise ValueError("no matching bounded capture interval")
    return dict(pilot_sha256=digest(setting_from / "results.json"), **projection["proposed"])


def run(d, work, simulate, cycles):
    if simulate:
        registered.simulate(d, work)
    row = registered.collect(d, work)
    t, s = registered.trace.read_raw(work / "trace.raw", d["source"]["stop_ps"])
    measure.read(d, row, work, t, s, cycles)
    (work / "results.json").write_text(json.dumps(row, indent=2, allow_nan=False) + "\n")
    iv = energy.save_current(work / "current.iv.gz", t, s["i(vdd)"])
    power = dict(iv_sha256=iv)
    if not d["stress"]:
        power["integral"] = energy.integrate(t, s["i(vdd)"], d["source"])
    else:
        power["total_pj"] = energy.integrate(t, s["i(vdd)"], d["source"])["total_pj"]
    (work / "power.json").write_text(json.dumps(power, indent=2, allow_nan=False) + "\n")
    print(row["energy_pj"], row["errors"], row.get("output", {}).get("margin_ps"))
    return row["passed"]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--block", choices=ROUTES, default="tile")
    parser.add_argument("--period", type=int, default=624)
    parser.add_argument("--high", type=int, default=303)
    parser.add_argument("--phase", type=int, default=-135)
    parser.add_argument("--cycles", type=int, choices=(2, 3), default=3)
    parser.add_argument(
        "--from-dot", type=Path, help="select period and capture index from a 624 ps pilot directory"
    )
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    if args.from_dot:
        if (args.block, args.period, args.high, args.phase, args.cycles) != ("tile", 624, 303, -135, 3):
            parser.error("use the default tile and pulse settings with --from-dot")
        frozen_plan = frozen(args.from_dot)
        args.period, args.cycles = frozen_plan["period_ps"], frozen_plan["cycles"]
    d = design(args.block, args.period, args.high, args.phase, args.stress)
    if args.from_dot:
        d["annotation"]["transfer"]["frozen"] = frozen_plan
    print({k: v for k, v in d["annotation"]["transfer"].items() if k != "xor3_load_ff"}, flush=True)
    raise SystemExit(int(not run(d, args.work, args.simulate, args.cycles)))
