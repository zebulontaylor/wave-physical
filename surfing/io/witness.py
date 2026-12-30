"""Apply selected event-model failures to the physical final gate and latch."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.io import loaded
from surfing.io.boundary import CORNERS, HERE, SURF, edges

SOURCE = SURF.parents[1] / "wave-eda/surfing/variation/witness.json"
INPUTS = HERE / "stress_inputs.json"


def select():
    selected = []
    for row in json.loads(SOURCE.read_text()):
        c, op = row["corner"], row["gate"]["op"]
        if (c, op) not in (("ss", "sxor"), ("ss", "sbuf"), ("ff", "sxor")):
            continue
        p = row["period_ps"]
        frames = []
        for f in row["frames"]:
            if f["output"]["bit"] or any(a["bit"] for a in f["inputs"]):
                raise ValueError("expected a repeated zero")
            if f["root_ps"] != 300 + p * f["launch"]:
                raise ValueError("unexpected launch origin")
            frames.append(
                dict(
                    launch=f["launch"],
                    word=f["word"],
                    data=[[a["rise_ps"], a["width_ps"]] for a in f["inputs"]],
                    fast=[f["fast_rise_ps"], f["estimated_width_ps"]],
                )
            )
        selected.append(
            dict(
                corner=c,
                op=op,
                id=row["gate"]["id"],
                period=p,
                target=row["target"],
                mode=row["mode"],
                percent=row["percent"],
                frames=frames,
            )
        )
    if len(selected) != 3:
        raise ValueError("unexpected receiver witnesses")
    return dict(sha256=sha256(SOURCE.read_bytes()).hexdigest(), cases=selected)


def template(points, v):
    """Use the first measured pulse's shape from an active operand or fast pin."""
    t, y = zip(*points)
    a, b = edges(t, y, v / 2)[:2]
    if (a[1], b[1]) != (1, 0):
        raise ValueError("unexpected pulse")
    w = b[0] - a[0]
    shape = [(x - a[0], z) for x, z in points if a[0] - 0.55 * w < x < b[0] + 0.50 * w]
    shape.insert(0, (-0.58 * w, 0))
    shape.append((1.53 * w, 0))
    return w, shape


def event(shape, v, stamp, width):
    base, points = shape
    x, y = zip(*points)
    (a, _), (b, _) = edges(x, y, 0.8 * v)
    if a + base - b >= width:
        raise ValueError("witness pulse too short")
    result = []
    for offset, value in points:
        frac = min(1, max(0, (offset - a) / (b - a)))
        result.append([round(stamp + offset + frac * (width - base), 6), value])
    (rise, _), (fall, _) = edges(*zip(*result), v / 2)
    if abs(rise - stamp) > 0.001 or abs(fall - rise - width) > 0.001:
        raise ValueError("witness timing mismatch")
    return result


def generate(row, history):
    corner = row["corner"]
    v = CORNERS[corner].v
    source = json.loads(loaded.INPUTS.read_text())[corner]["pins"]
    node = 474 if row["op"] == "sxor" else 483
    frames = deepcopy(row["frames"])
    period = row["period"]
    if history and row["target"] == 0:
        # Introduce one previous launch to force the initially clear latch high.
        frames.insert(0, dict(frames[0], launch=-1))
    target = next(i for i, f in enumerate(frames) if f["launch"] == row["target"])
    roots = [300 + i * period for i in range(len(frames))]
    samples = [root + 2 * period for root in roots]
    stop = samples[-1] + period
    pins = {name: [[0, 0]] for name in loaded.inputs(node)}
    bits = ""
    for i, (frame, r) in enumerate(zip(frames, roots, strict=True)):
        high = history and i == target - 1
        bits += "1" if high else "0"
        for j, (driver, (a, w)) in enumerate(zip(loaded.DRIVERS[node], frame["data"], strict=True)):
            pin = ("t" if high and j == 0 else "n") + str(driver)
            shape = template(source[f"n{driver}"], v)
            pins[pin] += event(shape, v, r + a, w)
        fast = f"f{node}"
        pins[fast] += event(template(source[fast], v), v, r + frame["fast"][0], frame["fast"][1])
    for events in pins.values():
        events.append([stop, 0])
        if any(b[0] <= a[0] for a, b in zip(events, events[1:])):
            raise ValueError("overlapping source points")
    tag = f"w{row['id']}_{'toggle' if history else 'repeat'}"
    return node, dict(stop_ps=stop), pins, bits, roots, samples, tag


def cases():
    for row in json.loads(INPUTS.read_text())["cases"]:
        for previous in (False, True):
            node, *args = generate(row, previous)
            for layout in (False, True):
                yield row["corner"], node, layout, *args


def extras():
    return {
        p: sha256((SURF / p).read_bytes()).hexdigest()
        for p in ("io/witness.py", "io/stress_inputs.json")
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="compare times with wave-eda holdout replay"
    )
    args = parser.parse_args()
    if args.check and select() != json.loads(INPUTS.read_text()):
        raise ValueError("holdout timing mismatch")
    loaded.prepare()
    rows = [loaded.run(*case) for case in cases()]
    loaded.report(rows, "witness.json", extras())


if __name__ == "__main__":
    main()
