"""Place, route or check a lowered graph with a saved FAST assignment."""

from argparse import ArgumentParser
import json
from pathlib import Path
from subprocess import CalledProcessError

from surfing.compile import fast
from surfing.compile_route import execute
from surfing.compile_route.planner import Recipe
from . import check, run


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("vectors", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--fast-plan", type=Path, required=True, help="gate assignment for this graph")
    parser.add_argument("--seed", type=int, default=37)
    parser.add_argument("--utilization", type=float, default=.55)
    parser.add_argument("--optimize", action="store_true", help="compare placements by estimated wire RC")
    parser.add_argument("--spread", action="store_true", help="spread movable cells to reduce pin crowding")
    parser.add_argument("--partition", action="store_true", help="compare regions grouped by shared operands")
    parser.add_argument("--wire-control", type=Path, help="repair measured detours on a matching prior layout")
    repair = parser.add_mutually_exclusive_group()
    repair.add_argument("--guides", action="store_true", help="shorten eligible global routing detours")
    repair.add_argument("--guide-control", type=Path, help="use loads from a matching route with original guides")
    repair.add_argument("--ripup", action="store_true", help="reroute competing guides at capacity")
    repair.add_argument("--ripup-batch", action="store_true", help="select joint guide changes across groups")
    parser.add_argument("--timeout", type=int, default=execute.TIMEOUT, help="OpenROAD time limit in seconds")
    parser.add_argument("--stagnation", type=int, default=0,
                        help="stop after this many identical nonempty DRC reports (0 or at least 3)")
    parser.add_argument("--drt-iterations", type=int, help="limit detailed routing passes to 1–64")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inputs-only", action="store_true", help="stop before OpenROAD")
    mode.add_argument("--check", action="store_true", help="rebuild and verify the saved layout")
    args = parser.parse_args()
    try:
        graph = json.loads(args.graph.read_text())
        selection = fast.load(args.fast_plan, graph)
        recipe = Recipe(args.utilization, args.seed, args.optimize)
        options = dict(selection=selection, recipe=recipe, spread=args.spread, guides=args.guides,
                       drt_iterations=args.drt_iterations, partition=args.partition, wire_control=args.wire_control,
                       guide_control=args.guide_control, ripup=args.ripup, ripup_batch=args.ripup_batch)
        if args.check:
            check(args.out, args.graph, args.vectors, **options)
        else:
            run(args.out, args.graph, args.vectors, inputs_only=args.inputs_only,
                timeout=args.timeout, stagnation=args.stagnation, **options)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, CalledProcessError) as error:
        parser.error(str(error))
    print(args.out/("audit.json" if (args.out/"audit.json").is_file() else "preflight.json"))


if __name__ == "__main__":
    main()
