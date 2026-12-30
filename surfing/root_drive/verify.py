"""Replay measured register decisions and check the upstream clock evidence."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import liberty, registered as reg
from surfing.registered_pvt import bench, limits, run
from surfing.root_drive import corners, drive, screens

HERE = Path(__file__).resolve().parent


def library(directory, corner="tt"):
    """Match the driver assumptions to the same Liberty used for latch and flop limits."""
    tables = limits.tables(corner)
    if limits.extract(directory, corner) != tables:
        raise ValueError(f"wrong {corner} latch and flop tables")
    path = directory / tables["file"]
    electrical = corners.electrical(corner)
    text = path.read_text()
    transition = []
    for name, expected in electrical["cap"].items():
        body = text.split(f'cell ("sky130_fd_sc_hd__{name}") {{', 1)[1].split("    cell (", 1)[0]
        pin = "GATE_N" if name == "dlxtn_1" else "A"
        block = body.split(f'pin ("{pin}") {{', 1)[1].split("}", 1)[0]
        cap = 1000 * float(re.search(r"\bcapacitance : ([\d.]+)", block)[1])
        if round(cap, 3) != expected:
            raise ValueError(f"different capacitance at {name}/{pin}")
        if name in drive.AREA:
            load = 1000 * float(re.search(r"max_capacitance : ([\d.]+)", body)[1])
            transition.extend(1000 * float(v) for v in re.findall(r"max_transition : ([\d.]+)", body))
            if round(load, 3) != electrical["max_load"][name]:
                raise ValueError(f"different load limit at {name}")
            area = float(re.search(r"\barea : ([\d.]+)", body)[1])
            if area != drive.AREA[name]:
                raise ValueError(f"different area at {name}")
    if round(min(transition), 3) != electrical["max_slew"]:
        raise ValueError("different transition limit")


def summary(row, route, count, high, feeder, period=640, *, corner="tt"):
    """Check coverage, load accounting, the applied waveform and the threshold verdict."""
    reference = reg.read(HERE.parent / "registered_route" / f"{route}.json")
    _, wire, _, inputs = reference["interface"]["nets"]["clk"]
    circuit = row["driver"]
    clocks = circuit["clocks"]
    tech = corners.electrical(corner)
    expected = drive.hardware(
        count, feeder, wire + len(inputs) * tech["cap"]["clkbuf_4"], tech["cap"], tech["max_load"]
    )
    meta = row.get("annotation", row)
    if (
        meta["route"] != route
        or meta["spef_sha256"] != reference["route"]["sha256"]["routed.spef"]
        or circuit["hardware"] != expected
        or clocks["buffers"]["pins"] != len(inputs)
    ):
        raise ValueError("wrong clock loads or route")
    if "annotation" not in row and "pulse" not in row:
        model = reg.read(liberty.HERE / "tight.json")["includes_sha256"]["hd.spice"]
        if row["hd_sha256"] != model or row["period_ps"] != period:
            raise ValueError("different HD models or test period")
    source = clocks["source"]
    if (
        row["high_ps"] != high
        or source["delay_ps"] != [0, 0]
        or source["interval_ps"] != [period, period]
        or source["high_ps"] != [high] * 2
        or source["low_ps"] != [period - high] * 2
        or source["rise_slew_ps"] != [48, 48]
        or source["fall_slew_ps"] != [48, 48]
    ):
        raise ValueError("wrong source waveform")
    if not (0 < circuit["energy_pj"] < row.get("energy_pj", float("inf"))):
        raise ValueError("invalid driver energy")
    for group, vals in clocks.items():
        for key, bounds in vals.items():
            if key.endswith(("_ps", "_v")) and not 0 <= bounds[0] <= bounds[1]:
                raise ValueError(f"invalid bounds on {group}/{key}")
        if not vals["bad_crossings"] and vals["peak_v"][0] < round(0.9 * bench.CORNERS[corner][0], 3):
            raise ValueError(f"weak peak on {group}")
    valid = drive.meets_limits(expected, clocks, circuit["intermediate_slew_ps"], tech["max_slew"])
    ok = valid and not row.get("errors")
    if "selected" in row:
        ok &= row["launch"]["passed"]
        ok &= row["pulse"]["passed"] if "pulse" in row else min(row["pulse_slack_ps"].values()) >= 0
    if circuit["passed"] != valid or row["passed"] != ok:
        raise ValueError("incorrect clock verdict")


def integrated(row, payload, *, full_tile=False, carry=False):
    reg.validate(row, payload, vectors=drive.carry_words() if carry else None)
    if full_tile:
        route, outputs, period, high, insertion = "tile_reg", 40, 624, 360, 304
        direct = reg.verify("registered-tile")
        if (
            not direct["passed"]
            or direct["high_ps"] != 303
            or direct["data_offset_ps"] != -135
            or any(row[k] != direct[k] for k in ("annotation", "coverage", "includes_sha256"))
            or row["output"]["read_ps"] != direct["output"]["read_ps"] + insertion
        ):
            raise ValueError("different readout or physical block")
        if not carry and (
            row["source"] != direct["source"]
            or [x["word"] for x in row["output"]["capture"]]
            != [x["word"] for x in direct["output"]["capture"]]
        ):
            raise ValueError("different stimulus or registered outputs")
        if row["annotation"] != tile_control()["annotation"]:
            raise ValueError("different 640 ps control layout")
    else:
        route, outputs, period, high, insertion = "dot4_reg", 10, 640, 329, 211
    summary(row, route, 1, high, 4, period)
    if (
        row["insertion_ps"] != insertion
        or row["data_offset_ps"] != insertion - 135
        or row["source"]["period_ps"] != period
        or row["output"]["read_ps"] != 4 * period + 160 + insertion
    ):
        raise ValueError("different fixed phase")
    clocks = row["driver"]["clocks"]
    for key in ("buffers", "close", "capture"):
        group = clocks[key]
        interface = row["interface"][key]
        if (
            any(group[k] != interface[k] for k in ("delay_ps", "high_ps", "low_ps"))
            or reg.span(group["rise_slew_ps"] + group["fall_slew_ps"]) != interface["slew_ps"]
        ):
            raise ValueError(f"inconsistent clock at {key}")
    edges = json.loads(payload)["half"]
    slots = range(outputs)
    groups = dict(
        capture=slots, early=[i for i in slots if i % 10 < 7], late=[i for i in slots if i % 10 >= 7]
    )
    for key, bits in groups.items():
        columns = [edges[f"pin_xout{i}_clk"]["rise_ps"] for i in bits]
        skew = reg.span([max(times) - min(times) for times in zip(*columns, strict=True)])
        intervals = reg.span([b - a for col in columns for a, b in zip(col, col[1:])])
        if (
            clocks[key]["skew_ps"] != skew
            or clocks[key]["pins"] != len(bits)
            or clocks[key]["interval_ps"] != intervals
        ):
            raise ValueError(f"incorrect {key} skew")


def tile_control():
    control = reg.verify("registered-tile-640")
    if (
        control["source"]["period_ps"] != 640
        or control["errors"] != {"capture": "negative capture margin"}
        or control["output"]["margin_ps"]["hold"] >= 0
    ):
        raise ValueError("expected a hold failure with a direct 640 ps clock")
    return control


def tile(row, high=370, period=640, phase=-143):
    summary(row, "tile_reg", 1, high, 4, period)
    if (
        row["phase_ps"] != 304 + phase
        or row["insertion_ps"] != 304
        or row["period_ps"] != period
        or row["selected"] != 532
        or row["step_ps"] != 5
        or row["source"]
        != dict(rise_ps=200, period_ps=period, stop_ps=900 + 3 * period, words=[0, (1 << 64) - 1, 0])
    ):
        raise ValueError("different tile boundary")
    clocks = row["driver"]["clocks"]
    if (
        row["launch"] != liberty.launch(row["observed"])
        or row["observed"]["delay"] != clocks["close"]["delay_ps"]
        or row["pulse_slack_ps"] != drive.pulse_slack(clocks["capture"])
    ):
        raise ValueError("different tile timing")
    for group, count in (("close", 64), ("capture", 40), ("early", 28), ("late", 12)):
        start, end = clocks[group]["delay_ps"]
        if clocks[group]["pins"] != count or not 304 < start <= end < 304 + period:
            raise ValueError(f"different {group} clocks")


def boundary(row, route, selected, corner, period, high, insertion, phase, rise=200):
    """Replay the sequential constraints for a driven three-clock tile at one corner."""
    summary(row, route, 1, high, 4, period, corner=corner)
    ref = reg.read(HERE.parent / "registered_route" / f"{route}.json")["route"]
    supply, temp, _, step = bench.CORNERS[corner]
    stop = rise + 3 * period + max(700, period)
    if (
        row["corner"] != corner
        or row["includes_sha256"] != corners.models(corner, ref)
        or row["liberty_sha256"] != limits.tables(corner)["sha256"]
        or row["selected"] != selected
        or row["supply_v"] != supply
        or row["temperature_c"] != temp
        or row["step_ps"] != step
        or row["source"] != dict(rise_ps=rise, period_ps=period, stop_ps=stop, words=[0, 2**64 - 1, 0])
        or row["insertion_ps"] != insertion
        or row["phase_ps"] != phase + insertion
    ):
        raise ValueError("different driven corner or phase")
    clks = row["driver"]["clocks"]
    if (
        row["launch"] != limits.launch(corner, row["observed"], period)
        or row["pulse"] != run.clock_screen(corner, period, row["pins"], insertion_ps=insertion)
        or row["observed"]["delay"] != clks["close"]["delay_ps"]
        or clks["close"]["pins"] != 64
    ):
        raise ValueError("different driven launch or width decision")
    for key in ("capture", "early", "late"):
        pins = [
            p for i, p in enumerate(row["pins"]) if key == "capture" or (key == "early") == (i % 10 < 7)
        ]
        if clks[key]["pins"] != len(pins):
            raise ValueError("incomplete capture group")
        for field in ("delay", "rise", "fall", "high", "low"):
            metric = field + ("_slew_ps" if field in ("rise", "fall") else "_ps")
            if reg.span([v for p in pins for v in p[field]]) != clks[key][metric]:
                raise ValueError(f"different {key} {field}")


def verify():
    rows = reg.read(HERE / "screens.json")
    for row, case in zip(rows, screens.CASES, strict=True):
        summary(row, *case)
        count = case[1]
        if (
            row["step_ps"] != 2
            or row["sinks"] != row["driver"]["clocks"]["buffers"]["pins"]
            or row["passed"] != bool(count)
        ):
            raise ValueError("different fanout verdict")
    integrated(reg.read(HERE / "dot.json"), (HERE / "dot-pins.json").read_bytes())
    integrated(reg.read(HERE / "tile.json"), (HERE / "tile-pins.json").read_bytes(), full_tile=True)
    carry = reg.read(HERE / "carry.json")
    integrated(carry, (HERE / "carry-pins.json").read_bytes(), full_tile=True, carry=True)
    if carry["errors"] != {"data_overlap": 1, "sink_overlap": 2} or not carry["output"]["passed"]:
        raise ValueError("expected carry reset failure with correctly captured results")
    tile(reg.read(HERE / "tile-boundary.json"))
    tile(reg.read(HERE / "tile-short.json"), high=336)
    screen = reg.read(HERE / "tile-624.json")
    tile(screen, high=360, period=624, phase=-135)
    pin_rows = reg.read(HERE / "tile-624-pins.json")
    boundary(pin_rows, "tile_reg", 532, "tt", 624, 360, 304, -135)
    if any(screen[key] != pin_rows[key] for key in screen.keys() & pin_rows.keys()):
        raise ValueError("different 624 ps boundary measurements")
    print(
        f"Checked {len(rows)} clock screens, registered dot, tile boundary, full tile and carry failure"
    )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--liberty", type=Path)
    args = parser.parse_args()
    if args.liberty:
        for corner in bench.CORNERS:
            library(args.liberty, corner)
    verify()
