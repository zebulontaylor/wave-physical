"""Replay selected native words through the unchanged 400 ps connected tile."""

import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[3] / "wave-eda")]
from surfing.compact.design import drive
from surfing.native import words
from surfing.optimized.run import build, design, tapered

INDICES = (0, 1, 8400, 8401, 8402, 8403)


def circuit():
    """Retain the first warning and the worst late-buffer transition, in order."""
    graph = build("tile", "fanout")
    sequence = words(graph, max(INDICES)+1)
    d = design("tile", graph_obj=graph, corner="tt", period=400, wn=1.15,
               spine_builder=tapered, by_output=True, energy=True,
               words=[sequence[i] for i in INDICES])
    return drive(d, 70)
