"""Pin nominal, raw and fitted forecasts before comparing with held-out routing."""

import json
from hashlib import sha256

from .run import HERE, MODES, PERIODS, TRIAL, digest, prepare, signature


def manifest():
    inputs = {
        key: digest(TRIAL / key) for key in ("graph.json", "placed.def", "cells.lef", "source.spice")
    }
    runs = {}
    for mode in MODES:
        for period in PERIODS:
            d = prepare(mode, period)
            runs[f"{mode}{period}"] = dict(
                deck_sha256=sha256(d["deck"].encode()).hexdigest(),
                cells_sha256=signature(d["cell_files"]),
                source=d["source"],
                prediction_sha256=d["annotation"].get("prediction_sha256"),
                ground_ff=d["annotation"].get("ground_ff"),
            )
    return dict(inputs=inputs, runs=runs)


if __name__ == "__main__":
    if manifest() != json.loads((HERE / "forecast.json").read_bytes()):
        raise SystemExit("forecast changed")
    print("All forecast decks match")
