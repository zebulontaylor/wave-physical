"""Check how the original folded dot responds to a moving launch edge."""

import json
import sys
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.relay_trim import deck
from surfing.routed_tracking import compare, fixture, measure
from surfing.tile.trace import read_raw


def run(case, root, measure_only=False):
    d = deck.design("original", "standard", period=680)
    d["deck"] = fixture.launch(d["deck"], fixture.SHIFTS[case])
    d["roots"] = ["injection", "pin_xb0_neg0_in"]
    folder = root / f"fixed_original_{case}"
    if not measure_only:
        print("Starting", folder, flush=True)
        deck.folded.stage(d, folder)
        deck.folded.simulate(folder)
    r = deck.folded.measure(d, folder)
    r["fixed_read_ps"] = r.pop("carry_read_ps")
    deck.folded.qualify(r)
    short = deck.folded.summary(r)
    short.update(deck.read_checks(d, folder))
    short.update(
        case=case, area_projection=deck.folded.projection(d), launch=r["launch"], timing=r["timing"]
    )
    t, v = read_raw(folder / "trace.raw", d["source"]["stop_ps"])
    short.update(measure.packed(d, t, v))
    short.update(clamped=[], root_shift_ps=fixture.SHIFTS[case])
    (folder / "results.json").write_text(json.dumps(r, indent=2, allow_nan=False) + "\n")
    (folder / "summary.json").write_text(
        json.dumps(short, separators=(",", ":"), allow_nan=False) + "\n"
    )
    print(case, r["verdict"], r["errors"], r["common_q_bands_ps"], flush=True)
    return short


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--scratch", type=Path, default=deck.DEFAULT)
    p.add_argument("--measure-only", action="store_true")
    args = p.parse_args()
    early, late = (run(case, args.scratch, args.measure_only) for case in ("early", "late"))
    motion = compare.deltas(early, late)
    (args.scratch / "fixed_original_motion.json").write_text(json.dumps(motion, indent=2) + "\n")
