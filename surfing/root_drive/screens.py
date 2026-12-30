"""Compare root driver strength and source duty before enabling the arithmetic."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.root_drive import drive

# Route, parallel outputs (zero selects clkbuf_4), source high time in ps,
# and assumed feeder capacitance in fF.
CASES = (
    ("dot4_reg", 0, 303, 4),
    ("dot4_reg", 1, 303, 4),
    ("dot4_reg", 1, 329, 4),
    ("dot4_reg", 1, 329, 16),
    ("tile_reg", 1, 303, 4),
    ("tile_reg", 3, 303, 4),
    ("tile_reg", 1, 370, 4),
    ("tile_reg", 3, 329, 4),
)


def run(dest, simulate):
    rows = []
    for name, count, high, feed in CASES:
        case = dest / f"{name}-{count}-{high}-{feed}"
        design = drive.screen(drive.reg.physical.BUILD / name, 640, high)
        d = drive.attach(design, count, feed_ff=feed)
        if simulate:
            drive.reg.simulate(d, case)
        result = drive.collect(d, case)
        rows.append(result)
        root = result["driver"]["clocks"]["port"]
        print(case.name, result["passed"], root["delay_ps"], root["high_ps"], flush=True)
    (dest / "screens.json").write_text(json.dumps(rows, indent=2, allow_nan=False) + "\n")
    return all(r["passed"] == bool(case[1]) for r, case in zip(rows, CASES, strict=True))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    raise SystemExit(int(not run(args.dest, args.simulate)))
