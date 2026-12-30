"""Place and route a compiled block with HD launch and capture banks."""

from argparse import ArgumentParser
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.compile import emit
from surfing.compile_route import execute, recovery, route as core
from surfing.compile_route.place import NoFit
from surfing.compile_route.planner import Recipe
from surfing.registered_route.audit import edge_supplies, supplies
from surfing.registered_route.run import route_tcl
from . import interface, place


def prepare(path, lower, vectors, *, folded=True, weak=False, recipe=Recipe(), edge_grid=False,
            spread=False, partition=False, wire_control=None, guides=False, drt_iterations=None,
            detour_limit_ff=None, ripup=False, ripup_batch=False):
    """Plan the custom rows first. The added banks have their own supply rows."""
    with TemporaryDirectory() as tmp:
        substrate = Path(tmp)/"custom"
        d, layout = core.prepare(substrate, lower, vectors, folded=folded, weak=weak, recipe=recipe,
                                 spread=spread, partition=partition, wire_control=wire_control)
        graph = place.prepare(path, d, layout)
        settings = dict(recipe=asdict(recipe), edge_grid=edge_grid)
        if drt_iterations is not None:
            settings["drt_iterations"] = drt_iterations
        if detour_limit_ff is not None:
            settings["detour_limit_ff"] = float(detour_limit_ff)
        if guides:
            settings["guides"] = True
        if ripup:
            settings["ripup"] = True
        if ripup_batch:
            settings["ripup_batch"] = True
        for name, enabled in (("spread", spread), ("partition", partition),
                              ("wire_control", wire_control is not None)):
            if enabled:
                settings[name] = True
                (path/f"{name}.json").write_bytes((substrate/f"{name}.json").read_bytes())
    # Keep the original stimulus for independent replay before rebinding other vectors.
    (path/"training.hex").write_bytes(vectors.read_bytes())
    core.write(path/"recipe.json", settings)
    return d, layout, graph


def validate(path, d, layout, *, edge_grid):
    """Check the final DEF for perimeter contacts whenever the wider mesh was requested."""
    audit = place.validate(path, d, layout)
    placed, routed = ((path/file).read_text() for file in ("placed.def", "routed.def"))
    def grid(text):
        return text.split("SPECIALNETS ", 1)[1].split("END SPECIALNETS", 1)[0]
    if audit["rails"] != supplies(routed) or grid(placed) != grid(routed):
        raise ValueError("supply geometry or row coverage changed after routing")
    if edge_grid:
        audit["edge_grid"] = edge_supplies(routed)
        if audit["edge_grid"] != edge_supplies(placed):
            raise ValueError("edge supply stripe or via counts changed after routing")
    return audit


def run(path, lower, vectors, *, folded=True, weak=False, recipe=Recipe(), edge_grid=False,
        attempts=1, spread=False, partition=False, inputs_only=False, timeout=execute.TIMEOUT,
        lock_timeout=execute.LOCK_TIMEOUT, stagnation=0, wire_control=None, guides=False,
        drt_iterations=None, detour_limit_ff=None, ripup=False, ripup_batch=False):
    if wire_control is not None and attempts != 1:
        raise ValueError("--wire-control needs --attempts 1 because the measured loads bind a single placement")

    def attempt(folder, current):
        if folder.exists():
            raise ValueError(f"select a fresh route directory: {folder}")
        try:
            d, layout, graph = prepare(folder, lower, vectors, folded=folded, weak=weak, recipe=current,
                                       edge_grid=edge_grid, spread=spread, partition=partition,
                                       wire_control=wire_control, guides=guides, drt_iterations=drt_iterations,
                                       detour_limit_ff=detour_limit_ff, ripup=ripup, ripup_batch=ripup_batch)
        except NoFit as error:
            # HD bank planning can run out of rows before any mixed views exist.
            folder.mkdir(parents=True, exist_ok=True)
            core.write(folder/"placement_failure.json", dict(failure="NoFit", error=str(error)))
            raise
        execute.route(folder, graph, inputs_only=inputs_only, timeout=timeout, lock_timeout=lock_timeout,
                      custom_tcl=route_tcl(edge_grid=edge_grid), stagnation=stagnation, guides=guides,
                      drt_iterations=drt_iterations, detour_limit_ff=detour_limit_ff,
                      ripup=ripup, ripup_batch=ripup_batch)
        if not inputs_only:
            try:
                core.write(folder/"audit.json", validate(folder, d, layout, edge_grid=edge_grid))
                execute.finish(folder)
            except Exception as error:
                execute.record_failure(folder, error)
                raise

    recovery.recover(path, recipe, attempts, attempt)


def check(path, lower, vectors, *, folded=True, weak=False, recipe=Recipe(), edge_grid=False, hardware=False,
          spread=False, partition=False, wire_control=None, guides=False, drt_iterations=None,
          detour_limit_ff=None, ripup=False, ripup_batch=False):
    """Reconcile requested inputs with the saved layout, then check every routed terminal."""
    if hardware:
        options = json.loads((path/"recipe.json").read_text())
        recipe = recovery.verify(path) or Recipe(**options["recipe"])
        edge_grid = options["edge_grid"]
        spread = options.get("spread", False)
        partition = options.get("partition", False)
        guides = options.get("guides", False)
        ripup = options.get("ripup", False)
        ripup_batch = options.get("ripup_batch", False)
        drt_iterations = options.get("drt_iterations")
        detour_limit_ff = options.get("detour_limit_ff")
        wire_control = path/"wire_control.json" if options.get("wire_control") else None
    else:
        recipe = recovery.verify(path, recipe)
    with TemporaryDirectory() as tmp:
        target = Path(tmp)/"rebuilt"
        d, layout, graph = prepare(target, lower, path/"training.hex" if hardware else vectors,
                                   folded=folded, weak=weak, recipe=recipe, edge_grid=edge_grid, spread=spread,
                                   partition=partition, wire_control=wire_control, guides=guides,
                                   drt_iterations=drt_iterations, detour_limit_ff=detour_limit_ff,
                                   ripup=ripup, ripup_batch=ripup_batch)
        execute.route(target, graph, inputs_only=True, custom_tcl=route_tcl(edge_grid=edge_grid),
                      guides=guides, drt_iterations=drt_iterations, detour_limit_ff=detour_limit_ff,
                      ripup=ripup, ripup_batch=ripup_batch)
        for item in target.iterdir():
            if item.read_bytes() != (path/item.name).read_bytes():
                raise ValueError(f"regenerated {item.name} differs")
    products = ("execution.json", "openroad.log", "inputs.json", "placed.def", "routed.def",
                "routed.spef", "results.json", "audit.json")
    if hardware or any((path/name).exists() for name in products):
        execute.verify(path)
        if validate(path, d, layout, edge_grid=edge_grid) != json.loads((path/"audit.json").read_text()):
            raise ValueError("saved registered audit differs from the rebuilt report")
    if hardware:
        from surfing.readout import registered
        from .bench import extracted
        replacement = emit.design(json.loads(lower.read_text()), emit.vectors(vectors),
                                  folded=folded, weak=weak)
        attached = interface.attach(replacement, layout.graph)
        names, _ = registered.terminals(attached["graph"], attached["devices"])
        return extracted(path, attached["graph"], names, attached["devices"])[1]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("vectors", type=Path)
    parser.add_argument("out", type=Path)
    emit.profile_options(parser)
    parser.add_argument("--optimize", action="store_true")
    parser.add_argument("--spread", action="store_true",
                        help="compare core placements with a local routing demand estimate")
    parser.add_argument("--partition", action="store_true",
                        help="group independent logic cones before placing the HD banks")
    parser.add_argument("--wire-control", type=Path,
                        help="score placement using extracted loads from a previous route of the same graph")
    repair = parser.add_mutually_exclusive_group()
    repair.add_argument("--guides", action="store_true",
                        help="check spare routing capacity and shorten eligible guides before detailed routing")
    repair.add_argument("--ripup", action="store_true", help="allow rerouting competing guides at capacity")
    repair.add_argument("--ripup-batch", action="store_true",
                        help="negotiate paths for groups of competing wires (requires SciPy)")
    parser.add_argument("--seed", type=int, default=37)
    parser.add_argument("--utilization", type=float, default=.55)
    parser.add_argument("--attempts", type=int, default=1)
    parser.add_argument("--edge-grid", action="store_true",
                        help="extend 3.2 µm met4 and met5 power stripes to the die edges")
    parser.add_argument("--timeout", type=int, default=execute.TIMEOUT)
    parser.add_argument("--stagnation", type=int, default=0,
                        help="retry after N repeated nonempty DRC reports (N >= 3, 0 disables)")
    parser.add_argument("--drt-iterations", type=int,
                        help="bound detailed routing to retain a diagnostic DEF on failure (1–64)")
    parser.add_argument("--detour-limit-ff", type=float,
                        help="retry placement before detailed routing on long guides above this load")
    parser.add_argument("--lock-timeout", type=int, default=execute.LOCK_TIMEOUT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inputs-only", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--check-hardware", action="store_true")
    args = parser.parse_args()
    try:
        options = dict(folded=not args.tight, weak=args.weak, edge_grid=args.edge_grid,
                       spread=args.spread, partition=args.partition, guides=args.guides,
                       drt_iterations=args.drt_iterations, detour_limit_ff=args.detour_limit_ff,
                       ripup=args.ripup, ripup_batch=args.ripup_batch,
                       wire_control=args.wire_control,
                       recipe=Recipe(args.utilization, args.seed, args.optimize))
        if args.check or args.check_hardware:
            check(args.out, args.graph, args.vectors, **options, hardware=args.check_hardware)
        else:
            run(args.out, args.graph, args.vectors, **options, attempts=args.attempts,
                timeout=args.timeout, lock_timeout=args.lock_timeout, inputs_only=args.inputs_only,
                stagnation=args.stagnation)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(args.out/("audit.json" if (args.out/"audit.json").exists() else "preflight.json"))


if __name__ == "__main__":
    main()
