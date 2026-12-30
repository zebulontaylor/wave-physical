"""Save verified summaries and signed current samples without duplicating transient decks."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.boost_power import check, run
from surfing.tile.trace import payload_sha256


def archive(src, dest):
    row = json.loads((src / "summary.json").read_bytes())
    mode, test = row["mode"], row["test"]
    name = f"{mode}_{test}"
    if (src.name != name or run.folded.digest(src / "run.sp") != row["deck_sha256"]
            or payload_sha256(src / "trace.raw") != row["samples_sha256"]
            or any(run.folded.digest(src / k) != h for k, h in row["includes_sha256"].items())):
        raise ValueError(f"Not the measured circuit for {name}")
    text = (src / "run.sp").read_text()
    if mode == "drive":
        original = text.replace(" vdd sxor3_drive\n", " vdd sxor3\n")
        rebuilt, plan = run.loads.select(original)
        if rebuilt != text or plan != row["annotation"]["drive"]:
            raise ValueError(f"Wrong selection on {name}")
        text = original
    row["original_deck_sha256"] = sha256(text.encode()).hexdigest()
    if test in check.REFERENCES:
        ref = json.loads((check.HERE.parent / check.REFERENCES[test]).read_bytes())
        if ref["deck_sha256"] != row["original_deck_sha256"]:
            raise ValueError(f"Different baseline circuit on {name}")
        check.reduction(row, ref)
    current = src / "supply.iv.gz"
    check.energy(row, current)
    if row["verdict"] == "pass":
        check.check_pass(row)
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(current, dest / f"{name}.iv.gz")
    (dest / f"{name}.json").write_text(json.dumps(row, indent=2, allow_nan=False) + "\n")
    print(name, row["verdict"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    args = parser.parse_args()
    for src in args.sources:
        archive(src, args.dest)
