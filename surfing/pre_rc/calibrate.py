"""Fit wire coefficients on one independent extracted layout."""

from argparse import ArgumentParser
from collections import defaultdict
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.pre_rc import estimate, guide
from surfing.pre_rc.validate import observed


def solve(values, columns, prior=None, scales=None):
    """Weight squared errors inversely with length to limit long-wire leverage."""
    a = np.asarray(values)
    length = a[:, :columns].sum(axis=1)
    w = np.sqrt(length)
    x = a[:, :-1]/w[:, None]
    y = a[:, -1]/w
    if prior is not None:
        d = np.diag(scales)
        x = np.vstack((x, d))
        y = np.hstack((y, d@prior))
    coefficients, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
    if rank != x.shape[1] or not np.all(np.isfinite(coefficients) & (coefficients > 0)):
        raise ValueError("calibration needs independent wires with positive fitted RC")
    return coefficients.tolist()


def fit(folder):
    layout = estimate.Placement(folder)
    prediction = estimate.predict(folder, model=None)
    rc, sink = observed(folder, prediction)
    cap = defaultdict(list)
    paths = []
    for net in rc:
        row = prediction["rc"][net]
        pins = [row["driver"], *row["sinks"]]
        (dx, dy), offsets = estimate.geometry([layout.pin(p) for p in pins])
        key = estimate.group(row["class"], len(row["sinks"]))
        cap[key].append((dx, dy, rc[net]["cap_ff"]))
        for p, (x, y) in zip(row["sinks"], offsets, strict=True):
            paths.append([x, y, 2 if x else 0, sink[p]])
    if set(cap) != {"cap_ff", "tree_cap_ff", "io_cap_ff"}:
        raise ValueError("missing calibration group")
    return dict({key:solve(values, 2) for key, values in cap.items()},
                resistance_ohm=solve(paths, 2))


def fit_guide(folder):
    rc, sink = observed(folder, estimate.predict(folder, model=None))
    cap, resistance = [], []
    for net, _, _, paths, profile in guide.features(folder, "route.guide"):
        cap.append([*profile, rc[net]["cap_ff"]])
        resistance.extend([*wire, sink[s]] for s, wire in paths.items())

    # Pull sparse layers toward the platform RC. Treat a via as equivalent
    # to 10 µm when setting the regularization weight, not its actual R.
    prior = [.214962, .136233]*3 + [.175, .175]
    return dict(profile_ff=solve(cap, 8, prior, [10]*8),
                resistance_ohm=solve(resistance, 4, guide.RAW["resistance_ohm"], [25]*4+[2.5]*3))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--guide", action="store_true")
    args = parser.parse_args()
    print(json.dumps((fit_guide if args.guide else fit)(args.folder), indent=2, sort_keys=True))
