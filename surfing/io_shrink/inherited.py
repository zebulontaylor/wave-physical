"""Screen extracted controller changes on the original dot4_folded coupled wires."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
SURF = HERE.parent
sys.path.insert(0, str(SURF.parent))
from surfing.folded_rc.run import prepare, stage, simulate, measure, qualify, summary
from surfing.layout.compare import read, flatten, combine_parallel, match
from surfing.layout.deck import shared
from surfing.relay_trim import deck as relay

BASE = SURF.parent / "build/surfing/compact_route/dot4_folded"
NARROW = SURF / "autocell/narrow.spice"
LIB = HERE / "controls.spice"


def merge(mode):
    """Verify port order and total channel width before selecting extracted subcircuits."""
    controls = LIB.read_text()
    old = NARROW.read_text()
    cells = read(controls)
    reference = read(old)
    io = {"surf_tx2", "surf_rx"}
    options = {"all": set(cells), "io": io, "timing": set(cells) - io, "original": set()}
    use = options[mode]

    def devices(defs, name):
        pins, params, body = defs[name]
        mos = [row for row in body if row[0][0].startswith("x")]
        return combine_parallel(flatten({name: (pins, params, mos)}, name))

    for name, (pins, _, _) in cells.items():
        if pins != reference[name][0]:
            raise ValueError(f"Port order differs at {name}")
        match(devices(reference, name), devices(cells, name), {p: p for p in [*pins, "0"]})
    result = old
    for name in sorted(use):
        pattern = rf"^\.subckt {name} .*?^\.ends$"
        (model,) = re.findall(pattern, controls, re.M | re.S)
        result, count = re.subn(pattern, model, result, flags=re.M | re.S)
        if count != 1:
            raise ValueError(f"Missing original {name}")
    return result, use


def design(route, mode, stress, relay_and=False):
    if relay_and:
        if route.resolve() != relay.ROUTE.resolve():
            raise ValueError("The relay substitution requires dot4_folded")
        d = relay.design("relay_and", "carry" if stress else "standard", period=680)
    else:
        d = prepare(route, period=680, corner="tt", read=1960, stress=stress)
    if d["name"] != "dot4" or d["cell_files"]["narrow.spice"] != shared(NARROW.read_text()):
        raise ValueError("Expected the folded reference dot with its original controls")
    text, selected = merge(mode)
    counts = Counter(d["generated"]["masters"].values())
    if not selected <= counts.keys():
        raise ValueError("Missing control instances")
    a = d["annotation"]
    reference = json.loads(NARROW.with_suffix(".json").read_text())
    compact = json.loads(LIB.with_suffix(".json").read_text())
    for manifest, path in ((reference, NARROW), (compact, LIB)):
        if manifest["sha256"][path.name] != sha256(path.read_bytes()).hexdigest():
            raise ValueError(f"Stale layout model {path}")
    savings = sum(counts[k]*(reference["cells"][k]["area_um2"]-compact["cells"][k]["area_um2"])
                  for k in selected)
    area = a.get("projected_cell_area_um2", a["cell_area_um2"])
    a.update(control_savings_um2=round(savings, 4), projected_cell_area_um2=round(area-savings, 4))
    warnings = Counter(
        line for line in (route / "openroad.log").read_text().splitlines() if "[WARNING" in line
    )
    a.update(
        preview=True,
        control_selection=mode,
        source_route_warnings=warnings,
        controls_spice_sha256=sha256(LIB.read_bytes()).hexdigest(),
        narrow_spice_sha256=sha256(NARROW.read_bytes()).hexdigest(),
        substituted_counts={k: counts[k] for k in sorted(selected)},
    )
    if selected:
        if d["deck"].count('.include "narrow.spice"') != 1:
            raise ValueError("Missing control include")
        d["deck"] = d["deck"].replace('.include "narrow.spice"', '.include "substitution.spice"')
        del d["cell_files"]["narrow.spice"]
        d["cell_files"]["substitution.spice"] = shared(text)
    return d


def run(path, route, mode, stress, measure_only, relay_and=False):
    d = design(route, mode, stress, relay_and)
    if not measure_only:
        stage(d, path)
        print(path, d["annotation"]["substituted_counts"], flush=True)
        simulate(path)
    r = measure(d, path)
    r["fixed_read_ps"] = r.pop("carry_read_ps")
    qualify(r)
    brief = summary(r)
    brief.update(stress=stress, launch=r["launch"])
    brief.update(relay.read_checks(d, path))
    if stress:
        brief["bit8"] = relay.witness(path, brief)
    for name, item in (("results", r), ("summary", brief)):
        (path / f"{name}.json").write_text(json.dumps(item, indent=2, allow_nan=False) + "\n")
    print(mode, stress, r["verdict"], r["errors"], r["common_q_bands_ps"], flush=True)
    later = brief["cross_extractor"]["guarded"]
    print("2000 ps guarded:", later, flush=True)
    return r["verdict"] == "pass" and later


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--route", type=Path, default=BASE)
    parser.add_argument("--mode", choices=("all", "io", "timing", "original"), default="all")
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--measure-only", action="store_true")
    parser.add_argument("--relay-and", action="store_true",
                        help="remove the assist devices from the buffers and AND gates")
    args = parser.parse_args()
    os.nice(max(0, 15 - os.nice(0)))
    raise SystemExit(int(not run(args.dest, args.route, args.mode, args.stress, args.measure_only, args.relay_and)))
