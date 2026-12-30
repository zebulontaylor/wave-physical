"""Add 25 mV to each local threshold magnitude in the extracted holdout replay."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.io import loaded, witness
from surfing.io.boundary import CORNERS, SURF
from surfing.tile.trace import read_raw

OFFSET = 0.025


def thresholds(node):
    library = "\n".join((SURF / name).read_text() for name in loaded.FILES[True])
    op = "sxor" if node == 474 else "sbuf"
    names = {"xbase": op, "xsense": op, "xrxbase": "surf_rx", "xrxsense": "surf_rx_sense2"}
    result = {}
    for path, cell in names.items():
        block = library.split(f".subckt {cell} ")[1].split(".ends")[0]
        devices = [line.split() for line in block.splitlines() if line.startswith("X")]
        count = {"sxor": 30, "sbuf": 26, "surf_rx": 18, "surf_rx_sense2": 18}[cell]
        if len(devices) != count:
            raise ValueError("unexpected extracted gate")
        for fields in devices:
            model = fields[5]
            if not ("pfet" in model or "nfet" in model):
                raise ValueError("unexpected transistor")
            device = "m" + fields[0][1:].lower()
            result[f"@m.{path}.{device}[delvto]"] = OFFSET * (-1 if "pfet" in model else 1)
    return result


def deck(corner, node, layout, params, pins):
    if not layout:
        raise ValueError("requires extracted devices")
    text = loaded.deck(corner, node, layout, params, pins)
    shifts = thresholds(node)
    control = "".join(f"alter {n} = {v}\nprint {n}\n" for n, v in shifts.items())
    return text.replace("\ntran ", f"\n{control}tran "), shifts


def run(corner, node, layout, params, pins, bits, roots, samples, tag):
    dest = loaded.OUT / corner
    text, expected = deck(corner, node, layout, params, pins)
    name = f"{tag}_local"
    source_file, log = [dest / f"{name}.{ext}" for ext in ("sp", "log")]
    raw = dest / "trace.raw"
    raw.unlink(missing_ok=True)
    source_file.write_text(text)
    subprocess.run(
        ["ngspice", "-n", "-b", source_file.name, "-o", log.name],
        cwd=dest,
        check=True,
        stdout=subprocess.DEVNULL,
        env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
    )
    msg = log.read_text().lower()
    values = {k: float(v) for k, v in re.findall(r"(@\S+\[delvto\])\s*=\s*(\S+)", msg)}
    if any(x in msg for x in ("error", "warning", "aborted")) or values != expected:
        raise RuntimeError(f"check {log}")
    t, tr = read_raw(raw, params["stop_ps"])
    result = dict(
        corner=corner,
        layout=layout,
        tag=tag,
        node=node,
        bits=bits,
        roots=roots,
        samples=samples,
        shift_mv=OFFSET * 1000,
        devices=len(values),
        deck_sha256=sha256(text.encode()).hexdigest(),
    )
    for label in ("base", "sense"):
        result[label] = loaded.measure(t, tr, label, bits, samples, roots, CORNERS[corner].v)
    print(
        corner,
        name,
        bits,
        *(result[k].get("reject", "pass") for k in ("base", "sense")),
        flush=True,
    )
    (dest / f"{name}.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def main():
    loaded.prepare()
    rows = [run(*args) for args in witness.cases() if args[2]]
    extras = witness.extras() | {"io/local.py": sha256(Path(__file__).read_bytes()).hexdigest()}
    loaded.report(rows, "local.json", extras)


if __name__ == "__main__":
    main()
