"""Drive a routed launch and capture boundary with the two-cell HD clock at one corner."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re

from surfing.readout import registered as reg
from surfing.registered_pvt import bench, limits, run
from surfing.root_drive import drive
from surfing.tile import trace


def electrical(corner):
    """Return pin loads and output limits in fF and the smallest transition limit in ps."""
    if corner == "tt":
        return dict(cap=drive.CAP, max_load=drive.MAX_LOAD, max_slew=drive.MAX_SLEW)
    pins = limits.tables(corner)
    final, buf, pre, out, slew = {
        "ff": (6.853, 675.669, 559.397, 1920.786, 1497.733),
        "ss": (5.848, 930.033, 830.088, 2844.248, 10000.000),
    }[corner]
    return dict(
        cap=dict(clkbuf_4=pins["buffer_pin_ff"], clkinv_2=pins["spare_pin_ff"], bufinv_16=final),
        max_load=dict(clkbuf_4=buf, clkinv_2=pre, bufinv_16=out),
        max_slew=slew,
    )


def models(corner, route):
    models = reg.libraries(route)
    for name in ("hd.spice", "models.spice"):
        models[name] = run.MODEL_HASHES[corner][name]
    return models


def design(route, corner, period, high, insertion, phase, rise):
    if not 0 < insertion < period:
        raise ValueError("insertion must be shorter than the period")
    block = drive.boundary(route, period, high, insertion + phase, tail=max(700, period))
    return bench.at_corner(drive.attach(block, 1, insertion), corner, rise=rise)


def measure(d, work):
    t, s = drive.samples(d, work)
    with (work / "trace.raw").open("rb") as stream:
        version = re.search(rb"ngspice-[\d.]+", stream.read(512))[0].decode()
    corner, source = d["corner"], d["source"]
    period, insertion = source["period_ps"], d["insertion_ps"]
    row = dict(
        route=d["annotation"]["route"],
        spef_sha256=d["annotation"]["spef_sha256"],
        deck_sha256=reg.replay.digest(d["deck"].encode()),
        samples_sha256=trace.payload_sha256(work / "trace.raw"),
        includes_sha256={p.name: reg.hd.digest(p) for p in sorted(work.glob("*.spice"))},
        liberty_sha256=limits.tables(corner)["sha256"],
        selected=d["selected"],
        ngspice=version,
        corner=corner,
        supply_v=d["supply_v"],
        temperature_c=d["temperature_c"],
        step_ps=d["step_ps"],
        source=source,
        high_ps=d["high_ps"],
        insertion_ps=insertion,
        phase_ps=d["data_offset_ps"],
        driver=drive.measure(d, t, s, **electrical(corner)),
    )
    route = reg.read(reg.replay.HERE.parent / "registered_route" / (row["route"] + ".json"))["route"]
    if (
        models(corner, route) != row["includes_sha256"]
        or route["sha256"]["routed.spef"] != row["spef_sha256"]
    ):
        raise ValueError("wrong boundary models or SPEF")
    row["pins"] = run.clock_rows(d, t, s)
    row["pulse"] = run.clock_screen(corner, period, row["pins"], insertion_ps=insertion)
    row.update(run.input_screen(d, t, run.normalized(s, d["supply_v"])))
    row["passed"] = all(row[key]["passed"] for key in ("driver", "launch", "pulse"))
    (work / "results.json").write_text(json.dumps(row, indent=2, allow_nan=False) + "\n")
    return row


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("route", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("corner", choices=tuple(bench.CORNERS))
    p.add_argument("period", type=int)
    p.add_argument("high", type=int)
    p.add_argument("insertion", type=int)
    p.add_argument("phase", type=int)
    p.add_argument("--rise", type=int, default=200)
    p.add_argument("--simulate", action="store_true")
    a = p.parse_args()
    d = design(a.route, a.corner, a.period, a.high, a.insertion, a.phase, a.rise)
    if a.simulate:
        bench.simulate(d, a.dest)
    row = measure(d, a.dest)
    print(row["driver"]["clocks"]["port"])
    print(row["launch"], row["pulse"])
    return int(not row["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
