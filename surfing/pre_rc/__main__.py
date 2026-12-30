"""Print wire RC estimates for a compact placement or a global guide."""

from argparse import ArgumentParser
import json
from pathlib import Path

from . import estimate, guide


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("trial_dir", type=Path)
    parser.add_argument("--guide", help="global guide filename relative to trial_dir")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--raw", action="store_true", help="use SKY130 HD layer coefficients")
    options.add_argument("--model", type=Path, help="JSON coefficients for the selected estimator")
    args = parser.parse_args()
    engine = guide if args.guide else estimate
    kwargs = dict(guide=args.guide) if args.guide else {}
    model = None if args.raw else args.model or engine.DEFAULT
    result = engine.predict(args.trial_dir, model=model, **kwargs)
    print(json.dumps(result, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
