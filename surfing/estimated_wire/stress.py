"""Freeze the placed prediction before a separate coupled run at 560 ps."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from .run import HERE, TRIAL, WORK, dot_design, measure, prepare, simulate, stage


def proposal(trial):
    d = prepare("placed", 560, trial)
    return dict(
        deck_sha256=sha256(d["deck"].encode()).hexdigest(),
        source=d["source"],
        annotation=d["annotation"],
        training_periods_ps=[720, 640, 600],
        reset_screen="Add largest positive same-pair trough underestimate at training periods.",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--coupled", action="store_true")
    p.add_argument("--work", type=Path, default=WORK)
    args = p.parse_args()
    plan = json.loads((HERE / "stress_plan.json").read_bytes())
    if proposal(TRIAL) != plan:
        raise ValueError("placed prediction changed")
    folder = args.work / "placed560"
    if args.coupled:
        if (
            not (folder / "results.json").is_file()
            or sha256((folder / "run.sp").read_bytes()).hexdigest() != plan["deck_sha256"]
        ):
            raise ValueError("finish the frozen placed forecast first")
        d = dot_design(TRIAL, 560, 70, (), coupled=True)
        folder = args.work / "coupled560"
        stage(d, folder)
        simulate(folder)
        r = measure(d, folder)
        (folder / "results.json").write_text(json.dumps(r, indent=2, allow_nan=False) + "\n")
        print(r["verdict"], r["errors"], r["common_q_bands_ps"])
    else:
        print(json.dumps(plan, indent=2))


if __name__ == "__main__":
    main()
