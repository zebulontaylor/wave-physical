"""Compare dot4 pulse mappings at TT.

Run from wave-physical with SKY130HD set. For the two-bank cut with four
branch delays, use --banks 2 --depth 14 --spread-ps 1500. Without --depth
the mapper chooses the tightest feasible depth for each bank count. The
original sweep ranks by cell area times minimum launch interval.
Use --first-spread-ps to sweep the primary-input cone independently and
compare estimated core density against launch period.
Use --compact for the explicit HD adders. With this option, --spread-ps
applies to all banks unless --first-spread-ps overrides the first bank.
"""

import argparse
from collections import Counter
from functools import partial
from hashlib import sha256
from itertools import product
import json
from math import ceil, sqrt
import os
from pathlib import Path
import re

from . import balance, map as mapper, pulse_schedule

LEF = Path(__file__).with_name("pulse_cell") / "pulse_relay.lef"
WEAK_UTIL = 0.47826086956521746


def relay_area(lef):
    macro, = re.findall(r"^MACRO pulse_relay\s(.*?)^END pulse_relay\s*$", lef.read_text(), re.M | re.S)
    size, = re.findall(r"\bSIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;", macro)
    width, height = map(float, size)
    return width * height


def measure(folder, liberty, relay_um2):
    design = json.loads((folder / "design.json").read_text())
    areas = dict(re.findall(r'cell \("sky130_fd_sc_hd__(\w+)"\)\s*\{.*?\barea\s*:\s*([\d.]+)',
                            (folder / "small.lib").read_text(), re.S))
    counts = Counter(c["type"] for c in design["cells"])
    relays = counts.pop(mapper.RELAY)
    static = sum(float(areas[kind]) * n for kind, n in counts.items())
    area = static + relays * relay_um2
    schedule = pulse_schedule.choose(pulse_schedule.estimate(folder / "design.json", liberty))
    (folder / "schedule.json").write_text(json.dumps(schedule, indent=2) + "\n")
    period = schedule["min_period_ps"]
    return dict(variant=folder.name, banks=len(design["banks"]), depth=design["depth_limit"],
                relays=relays, delays=sum(counts[k] for k in mapper.DELAYS),
                static_um2=round(static, 6), area_um2=round(area, 6), min_period_ps=period,
                area_period_um2_us=round(area * period / 1e6, 6),
                mapped_sha256=design["sha256"]["mapped.v"])


def projected_core_um2(area, util):
    """Fit complete SKY130 HD sites in the square requested by route.tcl."""
    side = ceil(sqrt(area / util)) * 1000
    # The core starts at 10 µm. Snap its lower bounds up to the site grid.
    width, height = (size * ((side + 10000) // size - ceil(10000 / size))
                     for size in (460, 2720))
    return width * height / 1e6


def rank(report, util):
    """Keep every tie on the period versus estimated core density frontier."""
    variants = report["variants"]
    for row in variants:
        area = row["area_um2"]
        period = row["min_period_ps"]
        core = projected_core_um2(area, util)
        row.update(estimated_core_um2=core, tile_cell_um2=4 * area,
                   gdots_s=1000 / period, gdots_s_mm2=1e9 / (period * core),
                   gtiles_s_mm2=1e9 / (period * 4 * area))
    variants.sort(key=lambda row: (-row["gdots_s_mm2"], row["min_period_ps"], row["variant"]))
    # At a given period only the densest entries can survive. A slower
    # entry must improve on the best density at every shorter period.
    frontier = []
    for row in sorted(variants, key=lambda v: v["min_period_ps"]):
        if frontier:
            best = frontier[-1]
            if row["gdots_s_mm2"] < best["gdots_s_mm2"]:
                continue
            if row["gdots_s_mm2"] == best["gdots_s_mm2"] and row["min_period_ps"] > best["min_period_ps"]:
                continue
        frontier.append(row)
    report["pareto"] = [row["variant"] for row in frontier]
    report["target_utilization"] = util


def screen(root, liberty, banks, depths, spreads, lef, estimate_um2, *,
           first_spreads=None, util=WEAK_UTIL, compact=False):
    if compact:
        from .compact import compile_dot
    else:
        compile_dot = partial(mapper.compile_dot, pulse=True)
    ranked = compact or first_spreads is not None
    if ranked:
        if (first_spreads is not None and not first_spreads) or not spreads:
            raise ValueError("expected spread targets")
        if any(value <= 0 for value in (*(first_spreads or []), *spreads)):
            raise ValueError("expected positive spread targets")
        if not 0.1 <= util <= 0.5:
            raise ValueError("expected utilization between 0.1 and 0.5")
        if any(len(set(values)) != len(values) for values in (first_spreads or [], spreads)):
            raise ValueError("duplicate spread target")
    if estimate_um2 is None:
        estimate_um2 = relay_area(lef)
        source = dict(lef=str(lef), sha256=sha256(lef.read_bytes()).hexdigest())
    else:
        source = dict(estimated=True)
    root.mkdir(parents=True, exist_ok=False)
    report = dict(relay_um2=estimate_um2, relay_source=source, variants=[], rejected=[])
    if compact:
        report["compact"] = True
    for n in banks:
        for depth in depths:
            name = f"b{n}" + (f"d{depth}" if depth is not None else "")
            base = root / name
            try:
                compile_dot(base, liberty, n, depth)
            except ValueError as err:
                # A Cartesian sweep can contain impossible cuts. Keep mapping
                # and arithmetic proof errors fatal.
                if not ranked or not re.fullmatch(
                        r"need at least \d+ levels across the stages|expected 1 to \d+ stages|"
                        r"no feasible cut|empty bank \d+", str(err)):
                    raise
                report["rejected"].append(dict(variant=name, reason=str(err)))
                continue
            report["variants"].append(measure(base, liberty, estimate_um2))
            for first, target in product(first_spreads or [None], spreads):
                prefix = name if first is None else f"{name}f{first}"
                out = root / f"{prefix}s{target}"
                # The original sweep only targets reset paths between banks.
                options = dict(first_spread=first or target) if ranked else dict(skip_first=True)
                try:
                    plan = balance.balance(base, out, liberty, spread=target, allowance=100,
                                           time_limit=1, **options)
                except ValueError as err:
                    report["rejected"].append(dict(variant=out.name, reason=str(err)))
                    continue
                if plan["edits"]:
                    report["variants"].append(measure(out, liberty, estimate_um2))
    if not ranked:
        report["variants"].sort(key=lambda v: v["area_period_um2_us"])
    else:
        rank(report, util)
    (root / "screen.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="fresh output directory")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    parser.add_argument("--banks", type=int, nargs="+", default=range(2, 9))
    parser.add_argument("--depth", type=int, nargs="+", default=[None])
    parser.add_argument("--compact", action="store_true",
                        help="map the compact dot and balance all banks by default")
    parser.add_argument("--spread-ps", type=int, nargs="+", default=[1500],
                        help="target spread after the first bank, or for all banks with --compact")
    parser.add_argument("--first-spread-ps", type=int, nargs="+",
                        help="sweep first-bank targets against every later-bank target")
    parser.add_argument("--util", type=float, default=WEAK_UTIL,
                        help="target utilization for projected core area with --compact or --first-spread-ps")
    relay = parser.add_mutually_exclusive_group()
    relay.add_argument("--fast-lef", type=Path, default=LEF)
    relay.add_argument("--relay-um2", type=float, help="explicit area estimate before LEF is available")
    args = parser.parse_args()
    if args.relay_um2 is not None and args.relay_um2 <= 0:
        parser.error("expected a positive relay area")
    try:
        result = screen(args.out, args.liberty, args.banks, args.depth, args.spread_ps,
                        args.fast_lef, args.relay_um2, first_spreads=args.first_spread_ps,
                        util=args.util, compact=args.compact)
    except ValueError as err:
        parser.error(str(err))
    for row in result["variants"]:
        if "pareto" in result:
            print(f"{row['variant']:19} {row['area_um2']:9.2f} µm²  {row['min_period_ps']:5} ps  "
                  f"{row['gdots_s_mm2']:.2f} Gdots/s/mm² core  "
                  f"{row['gtiles_s_mm2']:.2f} Gtiles/s/mm² cell")
            continue
        print(f"{row['variant']:16} {row['area_um2']:9.2f} µm²  {row['min_period_ps']:5} ps  "
              f"{row['area_period_um2_us']:.3f} µm²·µs")
    if "pareto" in result:
        print("Pareto (fastest first)", *result["pareto"])
    for row in result["rejected"]:
        print(f"{row['variant']} {row['reason']}")


if __name__ == "__main__":
    main()
