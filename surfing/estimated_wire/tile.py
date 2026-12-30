"""Check whether the placement-only SPICE model identifies the TX2 reset failure."""

import json
from argparse import ArgumentParser
from pathlib import Path

from surfing.compact_rc.deck import BUILD
from surfing.tile.trace import read_raw

from .compare import ACTUAL, collect, score
from .reset import troughs
from .run import HERE, TRIAL, WORK, placed_circuit


def replay(work):
    trial = TRIAL.with_name("cut2_tx2")
    route = BUILD / "tile640_coupled"
    fixture = placed_circuit(trial)[0]["graph"]
    frozen = json.loads((HERE / "tile_plan.json").read_bytes())
    target = json.loads((ACTUAL / "tile640_coupled.json").read_bytes())
    data = collect(
        640,
        work / "tile",
        {"runs": {"placed640": frozen}},
        trial=trial,
        modes=("placed",),
        actual_dir=route,
    )
    if data["coupled"]["samples_sha256"] != target["samples_sha256"]:
        raise ValueError("expected the archived coupled TX2 result")
    result = score(data, fixture)
    loads = json.loads((HERE / "loads.json").read_bytes())["tile"]
    for label, folder in (("placed", work / "tile/placed640"), ("coupled", route)):
        rec = data[label]
        t, v = read_raw(folder / "trace.raw", rec["source"]["stop_ps"])
        out = {}
        for row in loads["copies"]:
            pin = row["gate"]
            pair = [f"t{pin}", f"n{pin}"]
            gaps = troughs(t, v, pair)
            if label == "coupled" and row["last_reset"] != gaps[-1]:
                raise ValueError("wrong last inter-pulse interval")
            edges = rec["edges_fs"]
            out[str(pin)] = dict(
                last_reset=gaps[-1],
                gates_fs=edges["gates"][str(pin)],
                assist_fs=edges["assist"][f"f{pin}"],
            )
        result[label].update(
            copies=out,
            quality=rec["quality"],
            deck_sha256=rec["deck_sha256"],
            fixture_sha256=rec["fixture_sha256"],
        )
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=WORK)
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    outcome = replay(args.work)
    file = HERE / "tile_results.json"
    if args.save:
        file.write_text(json.dumps(outcome, indent=2, allow_nan=False) + "\n")
    elif outcome != json.loads(file.read_bytes()):
        raise ValueError("TX2 evaluation changed")
    for name, row in outcome.items():
        print(name, row["verdict"], row["errors"], row["copies"]["574"]["last_reset"])
