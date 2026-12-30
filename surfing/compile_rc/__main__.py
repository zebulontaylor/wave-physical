"""Estimate a compiler placement, optionally using global guides and checking measured RC."""

from argparse import ArgumentParser
import json
from pathlib import Path

from . import predict, score
from .report import read_layout


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--guide", nargs="?", const="route.guide", help="global guide filename in folder")
    p.add_argument("--limit", type=int, default=8, help="number of witnesses per diagnostic")
    p.add_argument("--summary", action="store_true", help="omit per-net and per-sink dictionaries")
    p.add_argument("--score", action="store_true", help="quick placement objective only")
    p.add_argument("--compare", action="store_true", help="also read completed extraction after prediction")
    args = p.parse_args()
    try:
        if args.score:
            if args.guide or args.compare:
                p.error("--score uses placement only")
            result = score(read_layout(args.folder))
        else:
            result = predict(args.folder, args.guide, args.limit)
            if args.compare:
                from .compare import compare
                result["comparison"] = compare(args.folder, result)
            if args.summary:
                del result["rc"], result["sink_r"], result["sink_rc_ps"]
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
