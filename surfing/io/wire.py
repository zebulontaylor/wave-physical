"""Measure the amplitude of the 140 µm loaded TX4 branch and the resulting ANDs."""

from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.io import fanout, margin

CASE = ("tt", 4, True, 1000, 140, False)


def report(text, meta, t, tr):
    row = dict(
        corner=CASE[0],
        period_ps=CASE[3],
        wire_um=CASE[4],
        wire_ff=CASE[4] * fanout.MET2[1],
        wire_ohm=CASE[4] * fanout.MET2[0],
    )
    row.update(margin.measure(False, fanout.STEP["tt"], text, meta, t, tr))
    data = margin.report([row])
    data["source_sha256"]["io/wire.py"] = sha256(Path(__file__).read_bytes()).hexdigest()
    path = fanout.BUILD / "wire.json"
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(path)


def main():
    fanout.sweep.fetch_models()
    text, meta = fanout.deck(*CASE)
    t, tr = fanout.simulate("tt", "shared4_1000_140", text, meta)
    report(text, meta, t, tr)


if __name__ == "__main__":
    main()
