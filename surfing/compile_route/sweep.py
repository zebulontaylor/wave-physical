"""Score batches of legal placement proposals without changing the search order."""

import atexit
from contextlib import contextmanager
from functools import cache
from math import isfinite
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from surfing.compile_rc.model import MODEL, SCALES
from surfing.pack_rows.place import DY
from surfing.pre_rc.estimate import group


@cache
def _worker():
    # Reuse the executable across sweeps of this process only.
    work = TemporaryDirectory()
    atexit.register(work.cleanup)
    executable = Path(work.name) / "sweep"
    subprocess.run(["g++", "-std=c++17", "-O3", "-ffp-contract=off",
                    str(Path(__file__).with_name("sweep.cpp")), "-o", str(executable)], check=True)
    return executable


def _pose(x, y, orient):
    return x, y, int(orient in ("FN", "S")), int(orient in ("FS", "S"))


def _setup(stream, costs, weight):
    from .optimizer import BIN
    from .partition import Limits
    from .spread import GRID, GridCosts

    grid = isinstance(costs, GridCosts)
    layout = costs.layout
    cells = {k: i for i, k in enumerate(layout.instances)}
    nets = {n: i for i, n in enumerate(sorted(costs.row))}
    step = GRID if grid else BIN
    side = round((layout.graph["core_um"] + 20) * 1000) // step + 3
    limits = costs.limits

    def send(*fields):
        stream.write(" ".join(map(str, fields)) + "\n")

    send(len(cells), len(nets), len(costs.bins), side, step, 0 if grid else DY // 2,
         int(sys.version_info >= (3, 12)), weight, limits["pair_ff"], *MODEL["resistance_ohm"])
    for pose in layout.instances.values():
        send(*_pose(*pose))
    for n in nets:
        row = costs.row[n]
        rail = costs.owner.get(n)
        cap, resistance = limits.get("max", -1), limits.get("ohm", -1)
        if rail:
            cap = min(cap, limits["rail_ff"]) if grid else limits["rail_ff"]
            if not grid:
                resistance = limits["rail_ohm"]
        if not grid and n in costs.leaves:
            cap = limits["leaf_ff"]
        scale = focus = 0
        if isinstance(costs, Limits):
            kind = costs.kinds[n]
            ceiling = costs.guard[kind, "cap_ff"]
            cap = min(cap, ceiling + 1e-9)
            resistance = min(resistance, costs.guard[kind, "max_res_ohm"] + 1e-9)
            if kind in ("branch", "leaf", "data"):
                scale = max(ceiling, 1.0)
                focus = costs.focus.get(n, 0)
        pins = [row["driver"], *row["sinks"]]
        send(nets.get(rail, -1), nets.get(costs.pairs.get(n), -1), cap, resistance, scale, focus,
             SCALES[row["class"]], *MODEL[group(row["class"], len(row["sinks"]))], len(pins))
        for p in pins:
            if p in layout.ports:
                send(-1, *layout.pin(p), 0, 0)
            else:
                name, terminal = p.split(":")
                width, height, offsets = layout.lef[layout.kind(name)]
                x, y = offsets[terminal]
                send(cells[name], x, y, width - 2*x, height - 2*y)
    for (x, y), value in costs.bins.items():
        send(x, y, value)
    return cells


@contextmanager
def batches(costs, weight):
    """Yield all trial scores. The worker advances by the first strictly best improvement."""
    with subprocess.Popen([_worker()], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        try:
            cells = _setup(proc.stdin, costs, weight)

            def scores(proposals):
                fields = [len(proposals)]
                for proposal in proposals:
                    fields.append(len(proposal))
                    for k, pose in proposal.items():
                        fields.extend((cells[k], *_pose(*pose)))
                proc.stdin.write(" ".join(map(str, fields)) + "\n")
                proc.stdin.flush()
                result = proc.stdout.readline().split()
                if len(result) != len(proposals):
                    raise ValueError("incomplete placement scores")
                values = [None if v == "-" else float(v) for v in result]
                if any(v is not None and not isfinite(v) for v in values):
                    raise ValueError("nonfinite placement score")
                return values

            yield scores
            proc.stdin.write("0\n")
            proc.stdin.close()
            if proc.wait():
                raise ValueError("placement scoring failed")
        finally:
            if proc.poll() is None:
                proc.kill()
