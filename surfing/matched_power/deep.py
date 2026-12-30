"""Measure a six-stage pipeline using the same TT I/O as the registered tile."""

import argparse
import json
from pathlib import Path
from urllib.request import urlopen

from surfing.extracted.run import simulate
from surfing.matched_power import pipe
from surfing.readout import registered
from surfing.reference import hd

HERE = Path(__file__).resolve().parent
ROUTE = pipe.ROOT/"build/trials/pipe6/route/tiledcompact_pipe"
ARCHIVE = pipe.ROOT/"pareto/gate/results/pareto_pipe6_floor.json"
WIDTHS = dict(launch=64, m1=256, m2=188, m3=120, m4=68, m5=60, result=40)
DEPTH = len(WIDTHS) - 1
PERIOD = 1379
MODELS = {8: "2d248069ec9f2eea71341a5b1aac46905533f7d9dbf9dc588676b3ef9ace77fe",
          16: "3ed30faa0667a26d546e91d24d5678439a1665a559ca208b993aaad2d0d6dbf2"}


def models(work):
    ports = pipe.stage(work)
    previous = hd.CACHE
    try:
        hd.CACHE = work
        for size, checksum in MODELS.items():
            kind = f"clkinv_{size}"
            path = work/(hd.PREFIX + kind + ".spice")
            if not path.is_file():
                with urlopen(f"{hd.HD}/cells/clkinv/{path.name}", timeout=30) as stream:
                    path.write_bytes(stream.read())
            if hd.digest(path) != checksum:
                raise ValueError(f"different {kind} model")
            count = size * 3 // 2
            geometry = dict(n=dict(fingers=size, width_nm=420*size, max_width_nm=420, lengths_nm=[150]),
                            p=dict(fingers=count, width_nm=1000*count, max_width_nm=1000, lengths_nm=[150]))
            ports[kind], body = hd.translate(kind, geometry)
            with (work/"dummy.spice").open("a") as dest:
                dest.write(body)
    finally:
        hd.CACHE = previous
    return ports


def circuit(work, period=PERIOD, *, stress=False):
    reference = json.loads(ARCHIVE.read_bytes())
    trial = json.loads((ROUTE/"trial.json").read_bytes())
    if (reference["trial_sha256"] != hd.digest(ROUTE/"trial.json")
            or reference["stage_widths"] != list(WIDTHS.values())
            or reference["cases"]["tt_1379"]["period_ps"] != PERIOD
            or not reference["cases"]["tt_1379"]["passed"] or period < PERIOD):
        raise ValueError("different pipeline or period below the guarded floor")
    hashes = {k: trial["sha256"][k] for k in ("routed.v", "routed.spef")}
    words = registered.operands("tile", stress=stress)
    elements, flops, stats = pipe.route(models(work), path=ROUTE, hashes=hashes,
                                      widths=WIDTHS, words=words)
    if any(ff["cell"] != "dfxtp_1" for ff in flops.values()):
        raise ValueError("unexpected register model")
    deck, flops, row = pipe.assemble(elements, flops, stats, words, period, DEPTH, batch=True)
    row.update(trial_sha256=reference["trial_sha256"], area_um2=trial["area_um2"], stress=stress)
    return deck, flops, row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--period", type=int, default=PERIOD)
    parser.add_argument("--stress", action="store_true")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    args.work.mkdir(exist_ok=False)
    deck, _, meta = circuit(args.work, args.period, stress=args.stress)
    (args.work/"run.sp").write_text(deck)
    print(json.dumps(meta, indent=2), flush=True)
    if args.simulate:
        simulate(args.work)
