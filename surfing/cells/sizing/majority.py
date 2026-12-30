"""Retest the weak majority pulse at finer resolution and with a larger pull-up."""

from itertools import product
import json

from match import BUILD, CORNERS, SIZED, characterize, stage, sweep


def trials():
    devices = SIZED.read_text()
    # Each polarity has a separate output inverter. Leave fanout one unchanged.
    old = "wn=0.6 wp=1.7"
    if devices.count(old) != 2:
        raise ValueError("expected two majority output inverters")
    wider = devices.replace(old, "wn=0.6 wp={fo==1 ? 1.7 : 1.8}")
    for corner, drive in product(CORNERS, ("ideal", "live")):
        yield "repair", corner, drive, wider, CORNERS[corner].step
    yield "refine", "tt", "live", devices, CORNERS["tt"].step/2


def main():
    sweep.fetch_models()
    for name, corner, drive, devices, step in trials():
        dest = BUILD / name / corner
        stage(dest, corner)
        if name == "repair":
            (dest.parent / "sized.spice").write_text(devices)
        rows = characterize(corner, True, "smaj", 2, drive == "live",
                            dest=dest, devices=devices, step=step)
        path = dest / f"{drive}.json"
        path.write_text(json.dumps(rows, indent=2, allow_nan=False)+"\n")
        print(path, [r for r in rows if "runt_v" in r], flush=True)


if __name__ == "__main__":
    main()
