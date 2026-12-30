"""Compare placement proposals under a common set of physical checks."""

from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import isfinite

from surfing.grouping.place import Rows
from surfing.pack_rows.place import DX, MARGIN, boundary, floorplan


@dataclass(frozen=True)
class Recipe:
    """The target is a ceiling on occupied sites after snapping the core to rows."""

    utilization: float = .55
    seed: int = 37
    optimize: bool = False

    def __post_init__(self):
        if not 0 < self.utilization <= 1:
            raise ValueError("utilization must be in (0, 1]")
        if type(self.seed) is not int or not 0 <= self.seed < 2**31:
            raise ValueError("seed must be a nonnegative 31-bit integer")


def legal(layout, reference=None):
    """Reject stale grids, moved timing anchors and changes to the circuit."""
    if reference is not None:
        for field in ("graph", "lef", "rows", "fixed"):
            if getattr(layout, field) != getattr(reference, field):
                raise ValueError(f"placement pass changed {field}")
        for name in sorted(reference.fixed):
            if layout.instances.get(name) != reference.instances[name]:
                raise ValueError(f"placement pass moved timing anchor {name}")
    if (layout.instances.keys() != layout.graph["cells"].keys()
            or layout.ports.keys() != layout.graph["ports"].keys()):
        raise ValueError("placement lost or added cells or ports")
    edge = round(1000*layout.graph["core_um"])
    if layout.rows != floorplan(edge):
        raise ValueError("placement changed the row grid")
    for k, (_, _, orient) in layout.instances.items():
        if orient not in ("N", "FN", "S", "FS"):
            raise ValueError(f"unknown orientation on {k}")
    rows = Rows(layout)
    for y, occupied in rows.row.items():
        if any(b[0]-a[1] == DX for a, b in zip(occupied, occupied[1:])):
            raise ValueError(f"one-site gap on row at y={y}")
    die = edge+2*MARGIN
    boundary(layout.ports, die, die)
    blocked = set()
    for name, (layer, a, b, c, d) in layout.ports.items():
        if layer == "met2":
            pitch, track, low, size = DX, (a+c)//2, b == 0, (140, 485)
        else:
            pitch, track, low, size = 680, (b+d)//2, a == 0, (800, 300)
        if (c-a, d-b) != size or (layer, low, track) in blocked:
            raise ValueError(f"illegal port shape or separation at {name}")
        blocked.update((layer, low, track+delta) for delta in (-pitch, 0, pitch))
    return rows


def evaluate(layout, *, reference=None, scorer=None):
    """Return comparable metrics for a legal placement. Lower cost wins."""
    if scorer is None:
        from surfing.compile_rc import score as scorer
    legal(layout, reference)
    metrics = scorer(layout)
    if not isfinite(metrics["cost"]) or metrics["cost"] < 0:
        raise ValueError("placement cost must be finite and nonnegative")
    return metrics


def select(layout, recipe, *, optimizer=None, scorer=None):
    """Retain the original if the proposed placement fails to reduce total cost."""
    if optimizer is None and recipe.optimize:
        from .optimizer import optimize as optimizer
    if scorer is None:
        from surfing.compile_rc import score as scorer
    base = evaluate(layout, scorer=scorer)
    record = dict(recipe=asdict(recipe), baseline=base, selected="baseline")
    if optimizer is None:
        return layout, record
    candidate = deepcopy(layout)
    details = optimizer(candidate, score=scorer, seed=recipe.seed)
    proposed = evaluate(candidate, reference=layout, scorer=scorer)
    record.update(proposed=proposed, details=details,
                  proposed_tcl_sha256=sha256(candidate.tcl().encode()).hexdigest())
    if proposed["cost"] < base["cost"]:
        record["selected"] = "optimized"
        return candidate, record
    return layout, record
