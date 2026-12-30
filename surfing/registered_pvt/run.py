"""Check the extracted registered tile, launch probe or loaded capture tree."""

import argparse
from array import array
from hashlib import sha256
import json
from pathlib import Path
import re

from surfing.readout import registered, replay
from surfing.registered_pvt import bench, limits
from surfing.sync.check import slews, transitions
from surfing.tile import trace
from surfing.tile.measure import span

HERE = bench.HERE
MODEL_HASHES = registered.read(HERE / "models.json")
REFERENCE = registered.read(HERE.parent / "registered_route/tile_reg.json")["route"]


def normalized(signals, supply):
    """The existing TT input and output checkers express every threshold relative to 1.8 V."""
    if supply == registered.VDD:
        return signals
    scale = registered.VDD / supply
    return {n: array("d", (v * scale for v in y)) for n, y in signals.items()
            if n not in ("i(vdd)", "amps")}


def footprint(d):
    bits = d.get("spare_bits", [])
    area = registered.read(HERE.parent / "area/hd.json")
    sites = area["cells"]["clkinv_2"]["sites"]
    extra = round(len(bits) * sites * area["height_um"] * area["width_um"], 4)
    cell = limits.tables(d["corner"])
    clock = d["annotation"]["clock"]
    return dict(spare_bits=bits, spare_area_um2=extra, pin_ff=cell["spare_pin_ff"] if bits else 0,
                root_with_pins_ff=round(clock["cap_ff"] + clock["sinks"] * cell["buffer_pin_ff"], 5))


def clock_rows(d, time, signals):
    roots = replay.roots(d)
    vdd = d["supply_v"]
    result = []
    for pin in d["capture_clocks"]:
        wave = signals[pin]
        for level in (.1, .5, .9):
            marks = trace.edges(time, wave, level * vdd)
            if [value for _, value in transitions(marks)] != [1, 0] * len(roots):
                raise ValueError(f"missing, short or extra pulse at {pin}")
        marks = trace.edges(time, wave, vdd / 2)
        rises = marks["rise_ps"]
        lows = [r - f for r, f in zip(rises[1:], marks["fall_ps"][:-1], strict=True)]
        slopes = slews(time, wave, vdd)
        if len(slopes) != 2 * len(roots):
            raise ValueError(f"bad slew count at {pin}")
        result.append(dict(pin=pin, high=span(trace.widths(marks)), low=span(lows),
                           rise=span(slopes[:len(roots)]), fall=span(slopes[len(roots):]),
                           delay=span([t - r for t, r in zip(rises, roots, strict=True)])))
    return result


def clock_screen(corner, period, rows, *, insertion_ps=0):
    """Apply each width constraint at its leading edge and flag uncharacterized slews."""
    if [r["pin"] for r in rows] != [f"pin_xout{i}_clk" for i in range(40)]:
        raise ValueError("incomplete capture clock bank")
    cell = limits.tables(corner)["dfxtp_1"]
    outside = []
    worst = {}
    for row in rows:
        for edge, kind in (("rise", "high"), ("fall", "low")):
            if not insertion_ps < row["delay"][0] <= row["delay"][1] < period + insertion_ps:
                raise ValueError(f"wrong edge at {row['pin']}")
            try:
                required = limits.pulse(cell, edge, row[edge], period)
            except ValueError:
                outside.append([row["pin"], edge, row[edge]])
                continue
            slack = round(row[kind][0] - required, 3)
            if kind not in worst or slack < worst[kind]["slack_ps"]:
                worst[kind] = dict(pin=row["pin"], observed_ps=row[kind][0],
                                   required_ps=required, slack_ps=slack)
    fail = any(w["slack_ps"] < 0 for w in worst.values())
    return dict(worst=worst, outside_table=outside, width_failure=fail, passed=not (outside or fail))


def input_screen(d, t, scaled):
    observed, witness = registered.arrival(d, t, scaled)
    result = limits.launch(d["corner"], observed, d["source"]["period_ps"])
    return dict(observed=observed, witness=witness, launch=result)


def sample(d, work, mode):
    """Bind the measurement to its generated deck, models and physical route."""
    if (work / "run.sp").read_text() != d["deck"]:
        raise ValueError("different transient deck")
    models = {p.name: sha256(p.read_bytes()).hexdigest() for p in work.glob("*.spice")}
    corner = d["corner"]
    if models != MODEL_HASHES[corner]:
        raise ValueError("different device models")
    if d["annotation"]["spef_sha256"] != REFERENCE["sha256"]["routed.spef"]:
        raise ValueError("unexpected tile route")
    log = (work / "run.log").read_text().lower()
    if re.search("warning|abort|error", log) or "no. of data rows" not in log:
        raise ValueError("incomplete or failed simulation")
    raw = work / "trace.raw"
    with raw.open("rb") as stream:
        version = re.search(rb"ngspice-[\d.]+", stream.read(512))[0].decode()
    t, s = trace.read_raw(raw, d["source"]["stop_ps"])
    period = d["source"]["period_ps"]
    row = dict(mode=mode, corner=corner, supply_v=d["supply_v"], temperature_c=d["temperature_c"],
               step_ps=d["step_ps"], period_ps=period, high_ps=d["high_ps"],
               phase_ps=d["data_offset_ps"], rise_ps=d["source"]["rise_ps"],
               selected=d.get("selected", d["annotation"]["cells"]), footprint=footprint(d),
               ngspice=version, deck_sha256=sha256(d["deck"].encode()).hexdigest(),
               spef_sha256=d["annotation"]["spef_sha256"], samples_sha256=trace.payload_sha256(raw),
               liberty_sha256=limits.tables(corner)["sha256"])
    if mode == "clock":
        row["clocks"] = clock_rows(d, t, s)
        row["screen"] = clock_screen(corner, period, row["clocks"])
        row["passed"] = row["screen"]["passed"]
    elif mode == "launch":
        row.update(input_screen(d, t, normalized(s, d["supply_v"])))
        row["passed"] = row["launch"]["passed"]
    else:
        from surfing.registered_pvt.tile import measure
        row.update(measure(d, work, t, s))
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("clock", "launch", "tile"))
    p.add_argument("corner", choices=tuple(bench.CORNERS))
    p.add_argument("period", type=int)
    p.add_argument("high", type=int)
    p.add_argument("phase", type=int)
    p.add_argument("work", type=Path)
    p.add_argument("--rise", type=int, default=200)
    p.add_argument("--spares", action="store_true")
    p.add_argument("--simulate", action="store_true")
    p.add_argument("--stress", action="store_true", help="use the nine TT transfer words")
    p.add_argument("--cycles", choices=(2, 3), type=int, default=3)
    a = p.parse_args()
    if a.stress and (a.mode != "tile" or a.corner != "tt" or a.cycles != 3):
        p.error("the transfer guard replay uses three-edge TT tile capture")
    d = bench.design(a.mode, a.corner, a.period, a.high, a.phase, a.rise, stress=a.stress)
    if a.spares:
        if a.mode == "launch":
            p.error("the launch probe omits the DFF leaves")
        d = bench.add_spares(d)
    d["cycles"] = a.cycles
    if a.simulate:
        bench.simulate(d, a.work)
    row = sample(d, a.work, a.mode)
    (a.work / "pvt.json").write_text(json.dumps(row, indent=2, allow_nan=False) + "\n")
    print(row.get("errors", row.get("screen", row.get("launch"))))
    return int(not row["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
