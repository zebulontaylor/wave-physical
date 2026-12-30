"""Full wire and per-sink reports for a compiler placement or global guide."""

from collections import Counter
import json
from pathlib import Path

from surfing.compact_repairs.guides import parse
from surfing.pre_rc import guide as routing
from surfing.pre_rc.estimate import check_values
from .model import Scorer, summary
from .risk import diagnose, sharing


def guided(layout, rows, boxes):
    """Use global routing detours and layer changes without reading detailed wires."""
    if rows.keys() != boxes.keys():
        raise ValueError("guide differs from loaded net inventory")
    pitch = Counter(min(c-a, d-b) for rects in boxes.values()
                    for a, b, c, d, z in rects).most_common(1)[0][0]
    if pitch <= 0:
        raise ValueError("invalid guide pitch")
    model = json.loads(routing.DEFAULT.read_text())
    for n, row in rows.items():
        lengths, paths, steps, profile = routing.trace(layout, row, boxes[n], pitch)
        cap = sum(c*l for c, l in zip(model["profile_ff"], profile, strict=True))
        sink_r = {p:sum(c*l for c, l in zip(model["resistance_ohm"], wire, strict=True))
                  for p, wire in paths.items()}
        length = sum(lengths[:4])
        row.update(sink_r=sink_r, max_res_ohm=max(sink_r.values()), cap_ff=cap,
                   length_um=length, guide_steps=steps,
                   detour_um=round(max(0., length-row["length_um"]), 9))
    return pitch


def predict_layout(layout, guide=None, limit=8):
    """Report a mutable in-memory placement. Optional guide is a parsed rectangle map."""
    scorer = Scorer(layout)
    rows = scorer.rows()
    pitch = guided(layout, rows, guide) if guide is not None else 6900
    sink_r = {}
    sink_rc_ps = {}
    for n, row in rows.items():
        paths = row.pop("sink_r")
        check_values(n, row["cap_ff"], paths)
        row["worst_sink"] = max(paths, key=paths.get)
        for pin, value in paths.items():
            if pin in sink_r:
                raise ValueError(f"duplicate sink {pin}")
            sink_r[pin] = value
            sink_rc_ps[pin] = value*row["cap_ff"]/1000
    sharing(layout, rows, guide, pitch)
    stage = "guide" if guide is not None else "placement"
    model = json.loads(Path(__file__).with_name("sharing.json").read_text())[stage]
    limits = diagnose(rows, scorer.groups["pairs"], model, limit)
    return dict(stage=stage, rc=rows, sink_r=sink_r, sink_rc_ps=sink_rc_ps, limits=limits,
                summary=summary(rows, scorer.groups["pairs"]))


def read_layout(folder):
    """Prefer the compiler's planned placement over any subsequent build artifacts."""
    if not (Path(folder)/"preflight.json").exists():
        from surfing.grouping.group import Placement
        return Placement(folder)
    from surfing.compile_route.place import read
    return read(folder)


def predict(folder, guide=None, limit=8):
    """Read only preflight placement inputs and the named global guide, if supplied."""
    layout = read_layout(folder)
    boxes = None if guide is None else parse((Path(folder)/guide).read_text())
    return predict_layout(layout, boxes, limit)
