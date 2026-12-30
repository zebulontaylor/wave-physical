"""Choose double-finger TX4 outputs by routed capacitance at fixed pin geometry."""

from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact_wire.run import BUILD, ROUTE, design, stimulus, prepare, stage, simulate
from surfing.compact_rc.deck import annotate, layout, tune
from surfing.extracted.cone import cone, summary
from surfing.layout.deck import shared
from surfing.wires.build import macro_text


def select(d, route, threshold=22, width=1200, reset=950, generate=False):
    """Map output fingers in LEF order t0, f0, t1, f1, t2, f2, t3, f3."""
    rc = json.loads((route/"rc.json").read_text())
    cells = json.loads((route/"graph.json").read_text())["cells"]
    routed = macro_text((route/"alternate.lef").read_text(), "surf_tx4")
    files, views, masks = {}, {}, {}

    def replace(match):
        index = int(match[1])
        kind, pins = cells[f"xtx{index}"]
        if kind != "surf_tx4" or index in masks:
            raise ValueError("expected one TX4 per input")
        outputs = [pins[f"{side}{j}"] for j in range(4) for side in "tf"]
        mask = sum(1 << i for i, wire in enumerate(outputs) if rc[wire]["cap_ff"] > threshold)
        masks[index] = mask
        name = f"surf_tx4_{mask:02x}"
        if name not in files:
            folder = BUILD/(f"tx{width}_{reset}" + (f"_{mask:02x}" if mask else ""))
            if generate:
                from surfing.compact_wire.tx import extract
                extract(width, reset, fingers=mask)
            text = (folder/"fanout.spice").read_text()
            view = json.loads((folder/"results.json").read_text())
            if (view.get("doubled_outputs_mask", 0) != mask
                    or view["output_wn_nm"] != width or view["reset_wp_nm"] != reset
                    or view["drc_errors"] or not view["original_lef"]
                    or macro_text((folder/"fanout.lef").read_text(), "surf_tx4") != routed
                    or any(sha256((folder/k).read_bytes()).hexdigest() != value
                           for k, value in view["sha256"].items())):
                raise ValueError("wrong transmitter model")
            files[name] = shared(text.replace("surf_tx4", name))
            views[name] = view
        return match[0].replace("surf_tx4", name)

    deck = re.sub(r"^Xtx(\d+) .* surf_tx4$", replace, d["deck"], flags=re.M)
    if not masks or " surf_tx4\n" in deck:
        raise ValueError("unmapped TX4")
    files = {**d["cell_files"], "fanout.spice": "".join(files.values())}
    meta = dict(threshold_ff=threshold, masks=masks, models=views,
                extra_fingers=sum(m.bit_count() for m in masks.values()))
    return dict(d, deck=deck, cell_files=files, annotation=dict(d["annotation"], split=meta))


def run(name, route=ROUTE, profile="strong", period=690, offset=100, ladder=(55,55,80,95,115),
        threshold=22, reset=950, width=1200, gates=(), coupled=False, generate=False,
        measure=False, clk2=None, carry_read=None, trim=False):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("choose a single build directory name")
    if gates:
        d, g = design(route)
        if carry_read or coupled or g["profile"] != ("short" if profile == "strong" else profile):
            raise ValueError("probe requires a matching route and grounded coupling")
        products = {gate["id"] for gate in d["graph"]["nodes"] if gate["level"] == 1}
        if not set(gates) <= products:
            raise ValueError("expected product gate indices")
        d = stimulus(d, 2, period, offset)
        stop = d["source"]["rise_ps"]+period+1450
        d = layout(cone(annotate(d, route), g, gates, stop), profile)
        ladder = ladder[:2]
    else:
        d = prepare(route, profile, 6, period, offset, coupled, carry_read=carry_read)
    d = select(tune(d, ladder, clk2=clk2), route, threshold, width, reset, generate)
    if trim:
        from surfing.compact_wire.reset import buffer
        if gates or profile != "strong":
            raise ValueError("buffer trim requires the strong full tile")
        model, meta = buffer(550, False)
        targets = [g["id"] for g in d["graph"]["nodes"] if g["level"] == 10 and g["op"] == "sbuf"]
        if len(targets) != 8:
            raise ValueError("expected eight buffers before the final adders")
        for i in targets:
            d["deck"], count = re.subn(rf"^(Xg{i} .* sbuf)$", r"\g<1>_trim", d["deck"], flags=re.M)
            if count != 1:
                raise ValueError(f"missing buffer at gate {i}")
        d["cell_files"]["strong.spice"] += model
        d["annotation"]["trim"] = dict(targets=targets, layout=meta)
    dest = BUILD/name
    if not measure:
        stage(d, dest)
        print(dest, flush=True)
        os.nice(10)
        simulate(dest)
    if gates:
        for key, text in d["cell_files"].items():
            if (dest/key).read_text() != text:
                raise ValueError(f"wrong model {key}")
        r = summary(d, dest, gates, stop)
        r.update(ladder=d["annotation"]["ladder"], split=d["annotation"]["split"],
                 data_offset_ps=offset)
        r["verdict"] = "fail" if any(g["failures"] for g in r["checks"].values()) else "pass"
    else:
        from surfing.compact_wire.measure import report
        r = report(d, dest)
    (dest/"results.json").write_text(json.dumps(r, indent=2, allow_nan=False)+"\n")
    print(dest, r["verdict"], r.get("errors", {}))
    return int(r["verdict"] == "fail")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--route", type=Path, default=ROUTE)
    parser.add_argument("--profile", default="strong")
    parser.add_argument("--period", type=int, default=690)
    parser.add_argument("--offset", type=int, default=100)
    parser.add_argument("--threshold", type=int, default=22)
    parser.add_argument("--ladder", type=int, nargs="+", default=(55,55,80,95,115))
    parser.add_argument("--clk2", type=int)
    parser.add_argument("--carry-read", type=int)
    parser.add_argument("--trim", action="store_true", help="use 0.55 µm level-10 buffers")
    parser.add_argument("--reset", type=int, default=950)
    parser.add_argument("--width", type=int, default=1200)
    parser.add_argument("--gates", type=int, nargs="+")
    parser.add_argument("--coupled", action="store_true")
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--measure", action="store_true")
    raise SystemExit(run(**vars(parser.parse_args())))
