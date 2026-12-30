"""Reproduce compact tile cuts in order, or recheck a single saved waveform."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_rc.deck import BUILD, HERE, prepare, simulate, stage
from surfing.compact_rc.loads import report as loads
from surfing.compact_rc.measure import report

# Compute the standard pair before looking at SPEF. The heavy triple then adds
# the adders whose inputs include t249 and n142 to the path through n237.
FRONT = (50, 50, 70, 80, 95)
HEAVY = dict(ladder=FRONT, tx="tx1200_420", carries=(591, 595, 619))
ASSIST = dict(mode="rc", ladder=(55, 55, 70, 80, 95), tx="tx1150_1150",
              offset=100, assist_ff=25)
CASES = {
    "ideal": ("strong_ideal", dict(mode="ideal")),
    "rc": ("strong_rc", dict(mode="rc")),
    "fast": ("fast", dict(mode="rc", ladder=(70, 70, 80, 80, 95), tx="tx1150_1150")),
    "slow": ("slow", dict(mode="rc", ladder=FRONT, tx="tx1150_420", period=740, offset=100)),
    "reset_control": ("reset_control", dict(mode="ideal", ladder=FRONT, tx="tx1150_420", period=920)),
    "reset": ("reset", dict(mode="rc", ladder=FRONT, tx="tx1150_420", period=920)),
    "assisted": ("assisted", dict(period=720, **ASSIST)),
    "heavy": ("heavy", dict(mode="rc", period=920, **HEAVY)),
    "heavy95": ("heavy95", dict(mode="rc", period=920, clk2=95, **HEAVY)),
    "heavy_clk": ("heavy_clk", dict(mode="rc", period=920, clk2=130, **HEAVY)),
    "heavy940": ("heavy940", dict(mode="rc", period=940, clk2=130, **HEAVY)),
    "heavy960": ("heavy960", dict(mode="rc", period=960, clk2=130, **HEAVY)),
    "heavyassist": ("heavyassist", dict(period=720, carries=HEAVY["carries"], **ASSIST)),
    "heavy640": ("heavy640", dict(period=640, carries=HEAVY["carries"], **ASSIST)),
    "stress": ("stress", dict(mode="rc", period=960, ladder=FRONT, clk2=130,
                              tx="tx1200_420", carries=(574, 594))),
    "stress640": ("stress640", dict(period=640, carries=(574, 594), **ASSIST)),
    "stress720": ("stress720", dict(period=720, carries=(574, 594), **ASSIST)),
}


def save(folder, name, data):
    (folder / (name + ".json")).write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*")
    parser.add_argument("--measure-only", action="store_true")
    parser.add_argument("--archive", action="store_true", help="replace matching evidence files")
    args = parser.parse_args()
    selected = args.names or list(CASES)
    if set(selected) - CASES.keys():
        parser.error("choose from " + ", ".join(CASES))
    records = HERE/"evidence" if args.archive else BUILD
    records.mkdir(parents=True, exist_ok=True)
    if "rc" in selected:
        save(records, "loads", loads())
    for name in selected:
        directory, params = CASES[name]
        d = prepare(**params)
        dest = BUILD/directory
        if not args.measure_only:
            stage(d, dest)
            simulate(dest)
        result = report(d, dest)
        save(dest, "results", result)
        if args.archive:
            save(records, name, result)
        print(name, result["verdict"], {k:len(v["failures"]) for k,v in result["checks"].items()},
              flush=True)


if __name__ == "__main__":
    main()
