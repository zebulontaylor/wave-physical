"""Repeat the routed monitor transients with extracted cell junctions and wiring C."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from pvt.analog import monitor
from pvt.cellrc.extract import BUILD, HERE
from surfing.reference import hd

GRID = monitor.ANCHORS + [("ss", -40, 1600), ("ss", -40, 1760), ("tt", 100, 1800)]
POINTS = [(*p, 40) for p in GRID] + [("tt", 25, 1800, 20), ("ss", -40, 1400, 20)]


def stage(dest, process):
    pins = monitor.stage(dest, process)
    cells = (HERE / "monitor.spice").read_text()
    (dest / "hd.spice").write_text(hd.hvt_models(process) + "\n" + cells)
    return pins


def run_name(value):
    name = Path(value)
    if name.parent != Path(".") or name.name in ("", ".."):
        raise argparse.ArgumentTypeError("expected a directory name")
    return name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", type=run_name, help="new run name inside build/pvt/cellrc")
    args = parser.parse_args()
    folder = BUILD / args.name
    folder.mkdir(parents=True)
    monitor.run_points(folder, POINTS, stage_cells=stage)
    report = monitor.collect(folder, POINTS)
    report["view_sha256"] = hd.digest(HERE / "monitor.spice")
    monitor.write_results(folder, report)


if __name__ == "__main__":
    main()
