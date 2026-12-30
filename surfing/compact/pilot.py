"""Reproduce the loaded one-bank latch and transmitter pilot."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact import launch
from surfing.tile.trace import payload_sha256

CASES = {
    "lp0": {},
    "lp1": dict(high=225, offset=-165),
    "lp2": dict(group=4, high=260, clk_ps=30, wire=4, spine=12, offset=-165),
    "lp3": dict(group=4, high=260, clk_ps=30, wire=3, spine=13, offset=-165),
}


def design(key):
    base = launch.circuit("cut2", 480)
    d = launch.pilot(launch.interface(base, **CASES[key]))
    counts = {"clkbuf_4":1+16//d["group"], "dlxtn_1":16, "surf_tx4":16}
    for cell, n in counts.items():
        if d["deck"].count(f" {cell}\n") != n:
            raise ValueError(f"wrong pilot load for {cell}")
    return d


def collect(rerun=False):
    root = launch.BUILD
    config = launch.HERE / "constraints.json"
    root.mkdir(parents=True, exist_ok=True)
    report = dict(constraints_sha256=sha256(config.read_bytes()).hexdigest(),
                  latch_spice_sha256=launch.DIGEST, cases={})
    with TemporaryDirectory(dir=root) as tmp:
        reference = Path(tmp)
        launch.run.stage_deck(design("lp1"), reference)
        launch.hd.stage(reference, "tt")
        (reference / "latch.spice").write_text(launch.latch())
        hashes = {p.name:sha256(p.read_bytes()).hexdigest() for p in reference.glob("*.spice")}
        report["includes_sha256"] = dict(sorted(hashes.items()))
    for key in CASES:
        d, dest = design(key), root / key
        if rerun:
            launch.simulate(d, dest)
        if ((dest / "run.sp").read_text() != d["deck"] or
                any(sha256((dest / name).read_bytes()).hexdigest() != h for name,h in hashes.items())):
            raise ValueError(f"stale experiment {key}")
        row = launch.observations(d, dest)
        check = launch.qualify(row)
        if check["passed"] != (key != "lp0"):
            raise ValueError(f"unexpected qualification outcome at {key}")
        report["cases"][key] = dict(
            configuration=d["frontend"], deck_sha256=sha256(d["deck"].encode()).hexdigest(),
            samples_sha256=payload_sha256(dest / "trace.raw"), observed=row, **check)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulate", action="store_true", help="requires empty pilot build paths")
    options = parser.parse_args()
    results = collect(options.simulate)
    output = launch.BUILD / "pilot.json"
    output.write_text(json.dumps(results, indent=2, allow_nan=False)+"\n")
    print(output)
