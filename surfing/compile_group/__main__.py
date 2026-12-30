"""Reassign timing leaves using a measured compiled placement."""

from argparse import ArgumentParser
from pathlib import Path

from surfing.compile_route import execute
from . import flow


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("graph", "vectors", "control", "out"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--cross-spines", action="store_true", help="exchange loads within one logic level")
    parser.add_argument("--guides", action="store_true")
    parser.add_argument("--stagnation", type=int, default=0)
    parser.add_argument("--timeout", type=int, default=execute.TIMEOUT)
    parser.add_argument("--lock-timeout", type=int, default=execute.LOCK_TIMEOUT)
    mode = parser.add_mutually_exclusive_group(required=True)
    for option in ("inputs-only", "route", "check", "check-hardware"):
        mode.add_argument("--"+option, action="store_true")
    args = parser.parse_args()
    paths = (args.out, args.graph, args.vectors, args.control)
    options = dict(cross_spines=args.cross_spines, guides=args.guides)
    try:
        if args.check or args.check_hardware:
            flow.check(*paths, **options, hardware=args.check_hardware)
        else:
            flow.run(*paths, **options, inputs_only=args.inputs_only, stagnation=args.stagnation,
                     timeout=args.timeout, lock_timeout=args.lock_timeout)
    except (OSError, KeyError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    print(args.out/"regroup.json")


if __name__ == "__main__":
    main()
