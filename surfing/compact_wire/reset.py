"""Replay the observed buffer inputs on an isolated extracted driver and its loads."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
from shutil import copyfile
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_wire.run import BUILD, HERE, design, simulate
from surfing.compact_rc.measure import extrema
from surfing.dense.compact import compact
from surfing.extracted.check import logic
from surfing.layout.deck import shared
from surfing.lean.family import library
from surfing.tile.measure import expected
from surfing.tile.trace import edges, payload_sha256, read_raw
from surfing.wires.build import macro_text
from abstract import lef
from build import reproduce
import compare


def buffer(width, generate=True):
    dest = BUILD/f"sbuf_{width}"
    if generate:
        c = compact("sbuf", 1200, width)
        base = macro_text((HERE.parent/"dense/strong.lef").read_text(), "sbuf")
        if base != macro_text(lef([c]), "sbuf"):
            raise ValueError("changed buffer metal or pins")
        reproduce(c, dest)
        raw = (dest/"readback/sbuf.spice").read_text()
        target = dest/"target.spice"
        target.write_text((HERE.parent/"and.spice").read_text()+library(keep=1.2, buf=width/1000))
        with patch.object(compare, "SCHEMATICS", [target]):
            view, count, _ = compare.extracted("sbuf", raw)
        if count != 10:
            raise ValueError("unexpected buffer device count")
        (dest/"sbuf.spice").write_text(view)
        (dest/"sbuf.lef").write_text(lef([c]))
        meta = dict(width_nm=width, drawn_fets=count, drc_errors=0, gds_roundtrip_match=True,
                    original_lef=True, mos_graph_match=True, sha256={
                        p:sha256((dest/p).read_bytes()).hexdigest()
                        for p in ("sbuf.spice", "sbuf.lef", "target.spice")})
        (dest/"results.json").write_text(json.dumps(meta, indent=2)+"\n")
    meta = json.loads((dest/"results.json").read_text())
    view = (dest/"sbuf.spice").read_text()
    if sha256(view.encode()).hexdigest() != meta["sha256"]["sbuf.spice"]:
        raise ValueError("stale buffer extraction")
    return shared(view.replace("sbuf", "sbuf_trim")), meta


def replay(width, time, signals, source):
    """Keep the 1202 output wires and terminate each in both actual load cells."""
    base = BUILD/"carry700"
    dest = BUILD/f"reset_{width}"
    dest.mkdir(exist_ok=True)
    lines = (base/"run.sp").read_text().splitlines()
    selected = [line for line in lines if re.match(r"Xg(?:1202|1216|1217) ", line)]
    if [line.split()[0] for line in selected] != ["Xg1202", "Xg1216", "Xg1217"]:
        raise ValueError("unexpected topology")
    driven = {"t1202", "n1202"}
    outputs = driven | {pin for row in selected[1:] for pin in row.split()[1:3]}
    inputs = {pin for row in selected for pin in row.split()[1:-4]} - outputs
    keep = set(outputs)
    while True:
        prev = len(keep)
        for row in lines:
            if row.startswith("Rrc"):
                a, b = row.split()[1:3]
                if a in keep or b in keep:
                    keep.update((a, b))
        if len(keep) == prev:
            break
    body = ["Replay sbuf 1202"]
    models = ("models.spice", "and.spice", "strong.spice")
    for key in models:
        copyfile(base/key, dest/key)
        body.append(f'.include "{key}"')
    meta = None
    if width != 1000:
        view, meta = buffer(width, False)
        body.append(view.strip())
        selected[0] = selected[0].replace(" sbuf", " sbuf_trim")
    body += [line for line in lines if line.startswith((".option", ".temp", ".param", "Vdd "))]
    for pin in sorted(inputs):
        body.append(f"V{pin} {pin} 0 PWL(")
        body += [f"+ {t:.9f}p {v:.10g}" for t, v in zip(time, signals[pin], strict=True)]
        body[-1] += ")"
    body += selected
    body += [row for row in lines if row.startswith(("Rrc", "Crc")) and row.split()[1] in keep]
    body += [f".save v({pin})" for pin in sorted(outputs)]
    body += [".control", "set num_threads=1", ".endc", ".tran 5p 6100p 0 5p", ".end", ""]
    (dest/"run.sp").write_text("\n".join(body))
    simulate(dest)
    t, s = read_raw(dest/"trace.raw", 6100)
    traces = {pin:edges(t, volts, .9) for pin, volts in s.items()}
    d, _ = design()
    bits = [expected(d["graph"], w)[1202] for w in source["words"]]
    issues = {}
    for pair in [("t1202", "n1202"), ("pin_xg1216_at", "pin_xg1216_af"),
                 ("pin_xg1217_at", "pin_xg1217_af")]:
        reason = logic(pair, bits, traces, s, t, 1.8)
        if reason:
            issues[pair[0]] = reason
    return dict(width_nm=width, layout=meta, errors=issues, **extrema(t, s, traces),
                positive=traces["t1202"], negative=traces["n1202"],
                deck_sha256=sha256((dest/"run.sp").read_bytes()).hexdigest(),
                samples_sha256=payload_sha256(dest/"trace.raw"))


def main():
    os.nice(10)
    data = json.loads((HERE/"evidence/carry700.json").read_text())
    path = BUILD/"carry700/trace.raw"
    for file, digest in {**data["includes_sha256"], "run.sp": data["deck_sha256"]}.items():
        if sha256((path.parent/file).read_bytes()).hexdigest() != digest:
            raise ValueError(f"changed input model {file}")
    if payload_sha256(path) != data["samples_sha256"]:
        raise ValueError("wrong input trace")
    t, s = read_raw(path, 6100)
    trials = []
    for width in (1000, 900, 800, 700, 600, 550):
        if width != 1000:
            buffer(width)
        test = replay(width, t, s, data["source"])
        print(width, test["errors"], test["highest_trough"], flush=True)
        trials.append(test)
    record = dict(source_sha256=data["samples_sha256"], trials=trials)
    (BUILD/"reset.json").write_text(json.dumps(record, indent=2)+"\n")


if __name__ == "__main__":
    main()
