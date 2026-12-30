"""Search proved single-rail dots at TT. Run from wave-physical.

python3 -B -m surfing.single_rail.optimize build/surfing/search --cuts 3
python3 -B -m surfing.single_rail.optimize build/surfing/rescore --routed DIR

The default seed is the P24 split carry. A timing estimate at or below the
target still needs pulse and read checks on the routed circuit.
"""

import argparse
from functools import lru_cache
import json
from math import fsum, isfinite
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from . import evidence, map as mapper, moves, pulse_schedule, route, screen, sizes
from ..compile.emit import vectors
from ..wires.report import digest


P24 = Path(__file__).with_name("evidence") / "carry5.tar.xz"
TRAIN = P24.parents[2] / "compile_dot/fast/carry.hex"
CAPS_FF = dict(D=1.4, E=1.4, FAST=3.4)
AREA_LIMIT = 2321.0


def read(path):
    return json.loads(path.read_text())


def seed(out, source=None):
    """Copy proof inputs into a fresh folder, leaving the original route untouched."""
    out.mkdir()
    names = ("source.v", "small.lib", "mapped.v", "design.json", "balance.json")
    if source is None:
        with tarfile.open(P24) as archive:
            for name in names:
                (out / name).write_bytes(archive.extractfile(name).read())
    else:
        for name in names:
            if name != "balance.json" or (source / name).exists():
                shutil.copyfile(source / name, out / name)


@lru_cache(maxsize=2)
def _library(liberty, liberty_sha256):
    # Read sizes and input loads from the same TT cells used by the mapper.
    with TemporaryDirectory() as tmp:
        areas = sizes.write_library(Path(tmp), liberty)
        text = (Path(tmp) / "small.lib").read_text()
    caps = {}
    for block in re.split(r'(?=^    cell \(")', text, flags=re.M)[1:]:
        kind = block.split('"')[1].removeprefix(mapper.PREFIX)
        pairs = re.findall(r'^        pin \("(\w+)"\) {\s+capacitance\s*:\s*([\d.eE+-]+);',
                           block, re.M)
        caps[kind] = {pin: float(value) * 1000 for pin, value in pairs}
    areas[mapper.RELAY] = screen.relay_area(screen.LEF)
    caps[mapper.RELAY] = CAPS_FF
    return areas, caps


def charged_ff(design, caps, rc, words):
    """Mean charged load per launch, including roots, wires and 6 fF per output.

    Repeat the training burst cyclically. After the first relay bank, each
    data net returns to its own reset value between words. Count one charge
    on either polarity of pulse. Ignore glitches and internal cell energy.
    """
    load = {net: row["cap_ff"] for net, row in rc.items()}
    reset = mapper.evaluate(design, 0, nets=True, reset=True)
    if (reset.keys() != load.keys() or not words or
            any(not isfinite(value) or value < 0 for value in load.values())):
        raise ValueError("expected complete wire loads and training words")
    for net in design["outputs"]:
        load[net] += 6
    clocks = set(design["phases"] + design["evaluates"])
    pulsed = set()
    for cell in design["cells"]:
        kind, pins = cell["type"], cell["pins"]
        output = mapper.output_pin(kind)
        for pin, net in pins.items():
            if pin != output:
                load[net] += caps[kind][pin]
        if kind == mapper.BUFFER and pins["A"] in clocks:
            clocks.add(pins[output])
        elif cell["stage"] or kind == mapper.RELAY:
            pulsed.add(pins[output])
    previous = mapper.evaluate(design, words[-1], nets=True)
    total = []
    for word in words:
        current = mapper.evaluate(design, word, nets=True)
        charged = {net for net in pulsed if current[net] != reset[net]}
        charged.update(net for net in load.keys() - pulsed if current[net] > previous[net])
        total.append(fsum(load[net] for net in clocks | charged))
        previous = current
    return round(fsum(total) / len(total), 6)


def _banks(folder, liberty):
    design, _ = moves._load(folder, liberty)
    return _validate_controls(design)


def _validate_controls(design):
    """Check the exact mapping and the bank and pulse-root assignments."""
    phases, evaluates = design["phases"], design["evaluates"]
    roots = phases + evaluates
    if (design["inputs"] != mapper.INPUTS or design["outputs"] != mapper.OUTPUTS or
            not phases or len(phases) != len(evaluates) or len(set(roots)) != len(roots)):
        raise ValueError("expected a single-rail dot with distinct pulse roots")

    # The collapsed arithmetic proof treats E and FAST as constants.
    # Check their provenance separately, including direct root connections.
    controls = {root: root for root in roots}
    banks = [set() for _ in phases]
    data_stage = dict.fromkeys(design["inputs"], 0)
    for cell in design["cells"]:
        stage, pins = cell["stage"], cell["pins"]
        if stage not in range(len(banks)):
            raise ValueError(f"invalid bank for {cell['name']}")
        kind = cell["type"]
        output = mapper.output_pin(kind)
        if cell["type"] == mapper.RELAY:
            if (controls.get(pins["E"]) != evaluates[stage] or
                    controls.get(pins["FAST"]) != phases[stage]):
                raise ValueError(f"wrong pulse wiring for {cell['name']}")
            banks[stage].add(cell["name"])
            inputs = [pins["D"]]
        elif "A" in pins and pins["A"] in controls:
            if kind != mapper.BUFFER:
                raise ValueError(f"invalid pulse driver {cell['name']}")
            controls[pins["X"]] = controls[pins["A"]]
            continue
        else:
            inputs = [net for pin, net in pins.items() if pin != output]
        if any(data_stage.get(net) != stage for net in inputs):
            raise ValueError(f"wrong data stage at {cell['name']}")
        data_stage[pins[output]] = stage + int(kind == mapper.RELAY)
    if {net for net, stage in data_stage.items() if stage == len(banks)} != set(design["outputs"]):
        raise ValueError("outputs must come from the final relay bank")
    if not all(banks) or [len(bank) for bank in banks] != [b["relays"] for b in design["banks"]]:
        raise ValueError("empty or inconsistent relay bank")
    return banks


def _check_timing(schedule, banks):
    """Require one complete D/E window per physical relay, even on a bypass."""
    if not 0 < schedule["min_period_ps"] <= schedule["period_ps"]:
        raise ValueError("invalid period")
    for index, (stage, names) in enumerate(zip(schedule["stages"], banks, strict=True)):
        rows = stage["relays"]
        if len(rows) != len(names) or {row["name"] for row in rows} != names:
            raise ValueError(f"incomplete relay timing in bank {index}")
        checks = {"setup", "hold", "lead", "tail", "recovery", "eval_high", "eval_low", "fast_high"}
        if index:
            checks.add("clear")
        for row in rows:
            slack = row["slack_ps"]
            if not checks <= slack.keys() or any(not isfinite(v) or v < 0 for v in slack.values()):
                raise ValueError(f"invalid slack at {row['name']}")


def _critical(timing):
    critical = []
    for i, stage in enumerate(timing["stages"]):
        for relay in stage["relays"]:
            slack = relay["slack_ps"]
            critical.append(dict(name=relay["name"], stage=i, slack_ps=min(slack.values()),
                                 checks=sorted(k for k, v in slack.items() if v == min(slack.values()))))
    worst = min(c["slack_ps"] for c in critical)
    return [c for c in critical if c["slack_ps"] == worst]


def score(folder, liberty, *, spef=None, placement=None, guard_ps=30, eval_width_ps=155,
          advance_ps=110, report_dir=None):
    """Score one mapping using estimated wiring or its audited route/design.spef."""
    from . import wire_estimate

    dest = report_dir or folder
    design_path = folder / "design.json"
    design, _ = moves._load(folder, liberty)
    banks = _validate_controls(design)
    hashes = design["sha256"]
    areas, caps = _library(liberty, hashes[mapper.TT])
    if spef is None:
        wiring = "estimated" if placement is None else "estimated_from_placement"
        spef = wire_estimate.write_spef(design_path, dest / "estimated.spef", placement=placement)
        rc = wire_estimate.estimate_rc(design_path, placement=placement)
        area = fsum(areas[c["type"]] for c in design["cells"])
    else:
        if spef.resolve() != (folder / "route/design.spef").resolve() or placement is not None:
            raise ValueError("use the audited route/design.spef without a placement estimate")
        wiring = "extracted"
        summary, _ = evidence.inventory(folder)
        rc = read(folder / "route/rc.json")
        area = summary["cell_area_um2"]
    bounds = pulse_schedule.estimate(design_path, liberty, spef, cap_ff=tuple(CAPS_FF.values()),
                                     paired=True)
    timing = pulse_schedule.choose(bounds, guard_ps=guard_ps, eval_width_ps=eval_width_ps,
                                   advance_ps=advance_ps, calibrated=eval_width_ps < 180)
    timing.update(estimated_pin_caps_ff=CAPS_FF, mapped_sha256=hashes["mapped.v"],
                  method="paired TT static estimate", transient_verified=False)
    _check_timing(timing, banks)
    critical = _critical(timing)
    words = [word for word, _ in vectors(TRAIN)]
    proxy = charged_ff(design, caps, rc, words)
    route.write_json(dest / "schedule.json", timing)
    return dict(variant=dest.name, mapped_sha256=hashes["mapped.v"], spef_sha256=digest(spef),
                wiring=wiring, area_um2=round(area, 6), energy_proxy_ff=proxy,
                min_period_ps=timing["min_period_ps"], critical=critical,
                relays=[bank["relays"] for bank in design["banks"]])


def key(row, target_ps=1000):
    """Minimize the miss first. At the target prefer the smaller switched load."""
    period = row["min_period_ps"]
    return (max(0, period - target_ps), row["energy_proxy_ff"], row["area_um2"],
            period, row["mapped_sha256"])


def frontier(rows):
    metrics = ("min_period_ps", "area_um2", "energy_proxy_ff")

    def dominates(a, b):
        return all(a[m] <= b[m] for m in metrics) and any(a[m] < b[m] for m in metrics)

    return [row["variant"] for row in rows if not any(dominates(other, row) for other in rows)]


def propose(folder, schedule, liberty, limit, *, area_limit=AREA_LIMIT):
    """Reserve part of the budget for mixed delays and pulse edits on the same timing."""
    from . import mixed_balance, pulse_groups

    if schedule.get("mapped_sha256") != digest(folder / "mapped.v"):
        raise ValueError("schedule belongs to a different mapping")
    data = moves.propose(folder, schedule, liberty, limit=limit)
    pulse = pulse_groups.propose(folder, schedule, liberty, limit=limit, fanout_limit=10)
    mixed = None
    if limit >= 3:
        mixed = mixed_balance.propose(folder, schedule, liberty, area_limit=area_limit or AREA_LIMIT,
                                       guard_ps=schedule["guard_ps"])
    n = min(len(pulse), max(int(limit > 1), limit // 4))
    keep = limit - n - int(mixed is not None)
    choices = data[:keep] + ([mixed] if mixed else []) + pulse[:n]
    return (choices + data[keep:] + pulse[n:])[:limit]


def apply(parent, out, liberty, move):
    """Defer arithmetic proof until selection. Never expand an unproved mapping."""
    from . import mixed_balance, pulse_groups

    if move["kind"] == "batch" and "slacks" in move:
        return mixed_balance.apply(parent, out, liberty, move, prove=False,
                                   area_limit=move["area_limit"], guard_ps=move["guard_ps"])
    backend = pulse_groups if move["kind"] == "pulse" else moves
    return backend.apply(parent, out, liberty, move, prove=False)


def search(out, liberty, *, sources=(), cuts=0, rounds=2, beam=2, moves_per_parent=8,
           area_limit=AREA_LIMIT, target_ps=1000, guard_ps=30, eval_width_ps=155,
           advance_ps=110, energy_limit_ff=None, routed=False):
    """Expand up to beam unvisited candidates each round and prove the final shortlist."""
    if guard_ps < 30 or eval_width_ps <= 40:
        raise ValueError("expected at least a 30 ps guard and E width above 40 ps")
    if (min(beam, moves_per_parent, target_ps, advance_ps) < 1 or
            min(cuts, rounds) < 0 or not isfinite(area_limit) or area_limit <= 0 or
            energy_limit_ff is not None and (not isfinite(energy_limit_ff) or energy_limit_ff <= 0)):
        raise ValueError("expected positive timing and budget limits and nonnegative rounds and cuts")
    if routed and (not sources or cuts or rounds):
        raise ValueError("routed rescoring needs existing routes and no new cuts or rounds")
    liberty = liberty.resolve()
    out.mkdir(parents=True)
    timing = dict(guard_ps=guard_ps, eval_width_ps=eval_width_ps, advance_ps=advance_ps)
    rows, rejected, seen, expanded = [], [], set(), set()
    report = dict(variants=rows, rejected=rejected, target_ps=target_ps, area_limit_um2=area_limit,
                  energy_limit_ff=energy_limit_ff, rounds=rounds, beam=beam, cuts=cuts,
                  moves_per_parent=moves_per_parent, **timing, training_sha256=digest(TRAIN),
                  liberty_sha256=digest(liberty), rtl_sha256=digest(mapper.RTL),
                  sta=subprocess.check_output(["sta", "-version"], text=True).strip(),
                  yosys=subprocess.check_output(["yosys", "-V"], text=True).strip())

    def consider(folder, parent, move, route_source=None):
        name = folder.name
        mapped = digest(folder / "mapped.v")
        identity = (mapped, digest(route_source / "route/design.spef") if route_source else None)
        if identity in seen:
            rejected.append(dict(variant=name, reason="duplicate", parent=parent, move=move))
            return
        seen.add(identity)
        try:
            if route_source:
                row = score(route_source, liberty, spef=route_source / "route/design.spef",
                            report_dir=folder, **timing)
            else:
                row = score(folder, liberty, **timing)
        except pulse_schedule.Infeasible as error:
            rejected.append(dict(variant=name, parent=parent, move=move, reason=str(error)))
            return
        row.update(parent=parent, move=move, proved=parent is None,
                   excess_ps=max(0, row["min_period_ps"] - target_ps))
        if row["area_um2"] > area_limit:
            rejected.append(dict(row, reason="area limit"))
        elif energy_limit_ff is not None and row["energy_proxy_ff"] > energy_limit_ff:
            rejected.append(dict(row, reason="charged load limit"))
        else:
            rows.append(row)

    def prove(row):
        if not row["proved"]:
            moves.prove(out / row["variant"], liberty)
            row["proved"] = True

    seeds = []
    for i, source in enumerate(sources or [None]):
        folder = out / (f"seed{i:02d}" if source else "p24")
        seed(folder, source)
        moves.prove(folder, liberty)
        seeds.append(folder)
        consider(folder, None, dict(kind="seed", source=str(source or P24)), source if routed else None)
    if cuts:
        from . import boundary_search
        generated = boundary_search.generate(out / "cuts", liberty, limit=cuts,
                                             source=seeds[0], area_um2=area_limit)
        for item in generated["variants"]:
            folder = out / ("cut_" + item["variant"])
            seed(folder, out / "cuts" / item["variant"])
            moves.prove(folder, liberty)
            consider(folder, None, dict(kind="cut", details=item))
        rejected.extend(generated["rejected"])
    for iteration in range(rounds):
        pending = [r for r in rows if r["variant"] not in expanded]
        if not pending:
            break
        for i, row in enumerate(sorted(pending, key=lambda r: key(r, target_ps))[:beam]):
            prove(row)
            parent = out / row["variant"]
            expanded.add(parent.name)
            choices = propose(parent, read(parent / "schedule.json"), liberty, moves_per_parent,
                              area_limit=area_limit)
            for j, move in enumerate(choices):
                folder = out / f"r{iteration + 1:02d}p{i:02d}m{j:02d}"
                try:
                    apply(parent, folder, liberty, move)
                except ValueError as error:
                    rejected.append(dict(variant=folder.name, parent=parent.name, move=move,
                                         reason=str(error)))
                    continue
                consider(folder, parent.name, move)
    rows.sort(key=lambda row: key(row, target_ps))
    selected = [row["variant"] for row in rows[:beam]]
    pareto = frontier(rows)
    for row in rows:
        if row["variant"] in selected or row["variant"] in pareto:
            prove(row)
    report.update(selected=selected, best=selected[0] if selected else None, pareto=pareto)
    route.write_json(out / "search.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="fresh directory for search.json and candidate folders")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--source", type=Path, action="append", help="seed dot directory, repeatable")
    source.add_argument("--routed", type=Path, action="append", metavar="DIR",
                        help="rescore an audited route without editing it, repeatable")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get(
        "SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    parser.add_argument("--target-ps", type=int, default=1000,
                        help="minimize the miss above this bound, then charged load (default 1000 ps)")
    parser.add_argument("--area-limit", type=float, default=AREA_LIMIT,
                        help="maximum cell area in µm² (default 2321)")
    parser.add_argument("--energy-limit-ff", type=float, help="maximum mean charged fF per training word")
    parser.add_argument("--cuts", type=int, default=0, help="additional timing cuts of the first seed")
    parser.add_argument("--rounds", type=int, help="search rounds, default 2 or 0 with --routed")
    parser.add_argument("--beam", type=int, default=2, help="parents per round and final shortlist size")
    parser.add_argument("--moves-per-parent", type=int, default=8)
    parser.add_argument("--guard-ps", type=int, default=30)
    parser.add_argument("--eval-width-ps", type=int, default=155,
                        help="candidate E width for timing, default 155 ps from P24")
    parser.add_argument("--advance-ps", type=int, default=110)
    parser.add_argument("--route-rounds", type=int, default=0, help="enable OpenROAD feedback rounds")
    parser.add_argument("--route-budget", type=int, default=4)
    parser.add_argument("--wave-route", action="store_true", help="enable wave routing during feedback")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--util", type=float, default=screen.WEAK_UTIL)
    args = parser.parse_args(argv)
    if args.rounds is None:
        args.rounds = 0 if args.routed else 2
    if args.eval_width_ps <= 40 or args.guard_ps < 30:
        parser.error("use an E width above 40 ps and a data guard of at least 30 ps")
    if args.route_rounds and args.route_budget < args.beam:
        parser.error("the route budget must cover the selected beam")
    if (args.route_rounds < 0 or args.route_budget < 1 or args.threads < 1 or
            not 0.1 <= args.util <= 0.5 or args.routed and args.route_rounds or
            args.wave_route and not args.route_rounds):
        parser.error("invalid routing options or request to reroute in --routed mode")
    options = dict(beam=args.beam, moves_per_parent=args.moves_per_parent, area_limit=args.area_limit,
                   energy_limit_ff=args.energy_limit_ff, target_ps=args.target_ps, guard_ps=args.guard_ps,
                   eval_width_ps=args.eval_width_ps, advance_ps=args.advance_ps)
    result = search(args.out, args.liberty, sources=args.routed or args.source, cuts=args.cuts,
                    rounds=args.rounds, routed=bool(args.routed), **options)
    print(args.out / "search.json", flush=True)
    if not result["selected"]:
        print("No admissible design. See the rejection reasons in search.json.")
        return 1
    def shortlist(report):
        for row in report["variants"][:args.beam]:
            print(f"{row['variant']} {row['wiring']} TT bound {row['min_period_ps']} ps  "
                  f"{row['area_um2']:.2f} µm²  {row['energy_proxy_ff']:.2f} charged fF/word", flush=True)

    shortlist(result)
    if args.route_rounds:
        from . import closure
        selected = [args.out / name for name in result["selected"]]
        routed = closure.optimize(selected, args.out / "physical", args.liberty.resolve(),
                                  rounds=args.route_rounds, route_budget=args.route_budget,
                                  threads=args.threads, util=args.util,
                                  wave_route=args.wave_route, **options)
        print(args.out / "physical/closure.json")
        shortlist(routed)
        return int(not routed["selected"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
