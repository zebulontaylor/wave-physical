"""Prepare or route a lowered graph using the measured SKY130 cells."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.compile.emit import profile_options
from . import execute, recovery
from .planner import Recipe
from .route import check_hardware, run, prepare, verify_audit


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("vectors", type=Path)
    p.add_argument("out", type=Path)
    profile_options(p)
    p.add_argument("--utilization", type=float, default=.55, help="maximum occupied fraction of row sites")
    p.add_argument("--seed", type=int, default=37, help="deterministic placement seed")
    p.add_argument("--optimize", action="store_true", help="compare a placement optimized for wire RC")
    p.add_argument("--spread", action="store_true", help="compare a placement with less routing congestion")
    p.add_argument("--partition", action="store_true", help="compare regions grouped by shared operands")
    p.add_argument("--wire-control", type=Path, help="repair measured detours on a matching prior layout")
    p.add_argument("--attempts", type=int, default=1,
                   help="maximum placement and routing attempts for recoverable failures")
    p.add_argument("--stagnation", type=int, default=0,
                   help="stop after this many identical detailed-route marker sets (0 or at least 3)")
    p.add_argument("--drt-iterations", type=int,
                   help="bound detailed routing to retain a diagnostic DEF on failure (1–64)")
    p.add_argument("--detour-limit-ff", type=float,
                   help="retry placement before detailed routing on long guides above this load")
    repair = p.add_mutually_exclusive_group()
    repair.add_argument("--guides", action="store_true", help="repair guides before detailed routing")
    repair.add_argument("--ripup", action="store_true", help="allow rerouting competing guides at capacity")
    repair.add_argument("--ripup-batch", action="store_true",
                        help="negotiate paths for groups of competing wires (requires SciPy)")
    repair.add_argument("--guide-control", type=Path, metavar="PATH",
                        help="target capacitive detours using a matched reference route")
    p.add_argument("--timeout", type=int, default=execute.TIMEOUT, help="OpenROAD time limit in seconds")
    p.add_argument("--lock-timeout", type=int, default=execute.LOCK_TIMEOUT,
                   help="route queue time limit in seconds")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--inputs-only", action="store_true", help="stop before OpenROAD")
    mode.add_argument("--check", action="store_true", help="rebuild inputs and verify existing outputs")
    mode.add_argument("--check-hardware", action="store_true",
                      help="verify a routed design using a different vector file")
    args = p.parse_args()
    cells = dict(folded=not args.tight, weak=args.weak)
    try:
        recipe = Recipe(args.utilization, args.seed, args.optimize)
        if args.check_hardware:
            check_hardware(args.out, args.graph, args.vectors, **cells)
        elif args.check:
            recipe = recovery.verify(args.out, recipe)
            with TemporaryDirectory() as tmp:
                rebuilt = Path(tmp)/"rebuild"
                d, layout = prepare(rebuilt, args.graph, args.vectors, **cells, recipe=recipe,
                                    spread=args.spread, partition=args.partition, wire_control=args.wire_control)
                execute.route(rebuilt, layout.graph, inputs_only=True, guides=args.guides,
                              guide_control=args.guide_control, drt_iterations=args.drt_iterations,
                              detour_limit_ff=args.detour_limit_ff, ripup=args.ripup, ripup_batch=args.ripup_batch)
                for file in rebuilt.iterdir():
                    if (args.out/file.name).read_bytes() != file.read_bytes():
                        raise ValueError(f"regenerated {file.name} differs")
                artifacts = ("execution.json", "openroad.log", "inputs.json", "placed.def", "routed.def",
                             "routed.spef", "results.json", "audit.json")
                if any((args.out/name).exists() for name in artifacts):
                    verify_audit(args.out, d, layout)
        else:
            run(args.out, args.graph, args.vectors, **cells, inputs_only=args.inputs_only,
                timeout=args.timeout, lock_timeout=args.lock_timeout, guides=args.guides, recipe=recipe,
                attempts=args.attempts, stagnation=args.stagnation, guide_control=args.guide_control,
                drt_iterations=args.drt_iterations, detour_limit_ff=args.detour_limit_ff,
                ripup=args.ripup, ripup_batch=args.ripup_batch,
                spread=args.spread, partition=args.partition, wire_control=args.wire_control)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        p.error(str(error))
    print(args.out/("audit.json" if (args.out/"results.json").exists() else "preflight.json"))


if __name__ == "__main__":
    main()
