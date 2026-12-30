"""Rebuild the receiver decks and replay archived captures without ngspice."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import connected, measure, precision, registered, replay, routed, stress

HERE = replay.HERE
PHASE = {"one": 1680, "two": 1560}


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def parity(report):
    """Compare the modeled boundary with each measured pipe2d schedule."""
    control = json.loads((HERE.parents[2] / "wave-lab/reports/surfing/comparison.json").read_bytes())
    fine = control["pipeline_floor"]["pipe2d"]
    grid = report["area"]["pipe2d_parity_um2"]
    budget = fine["prefill_um2"] * fine["period_ps"] / report["source"]["period_ps"]
    return {"100 ps grid": grid, "fine grid": budget}


def verify_replay(stream, row, kind):
    source = json.loads(replay.TT.read_bytes())
    inputs = replay.check_source(stream, source)
    phase = PHASE[kind]
    deck = replay.deck(stream, kind, phase)
    hashes = connected.libraries()
    require(
        row["kind"] == kind and row["inputs"] == inputs and row["step_ps"] == replay.STEP,
        "different pulse replay",
    )
    require(row["deck_sha256"] == replay.digest(deck.encode()), "different receiver circuit")
    require(
        row["includes_sha256"]
        == {k: hashes[k] for k in ("and.spice", "hd.spice", "io.spice", "models.spice")},
        "different models",
    )
    measured = row["measured"]
    info = measure.summary(stream, kind, phase, measured)
    require(info == row["summary"] and info["passed"], "incorrect replay margins or area")
    # The most constraining bit can lie on any of the measured clock leaves.
    start, end = measured["common_ps"]
    for point, reduce, key, direction in ((start, max, "setup_ps", -1), (end, min, "hold_ps", 1)):
        bounds = [
            reduce(r["offset_ps"][k] + direction * r[key] for r in measured["capture"]) for k in (0, 1)
        ]
        require(bounds[0] - 0.002 <= point <= bounds[1] + 0.002, "inconsistent latch aperture")
    return info


def verify_connected(report, payload):
    d = connected.circuit(report["kind"])
    require(report["deck_sha256"] == replay.digest(d["deck"].encode()), "changed tile deck")
    require(
        report["profile"] == connected.PROFILE and report["includes_sha256"] == connected.libraries(),
        "changed tile library",
    )
    for key in ("source", "supply_v", "temperature_c", "step_ps", "frontend"):
        require(report[key] == d[key], f"unexpected {key}")
    require(report["area"] == connected.price(d), "wrong boundary cost")
    require(report["events_sha256"] == replay.digest(payload), "changed pin measurements")
    require(report["launch"] == connected.launch.qualify(report["input"]), "wrong input timing")
    words = len(d["source"]["words"])
    tx = len(d["graph"]["inputs"])
    require(
        report["input"]["pulses"] == words * tx and report["input"]["min_peak_v"] >= 0.9 * connected.VDD,
        "wrong transmitter pulse count or peak",
    )
    tail = report["tail"]
    require(
        tail["data_pairs"] == tx + len(d["graph"]["nodes"])
        and tail["timing_pins"] == sum(map(len, d["pins"]["leaves"])),
        "wrong pin inventory",
    )
    require(
        0 < tail["quiet_ps"] <= d["source"]["stop_ps"] - replay.roots(d)[-1], "last wave did not drain"
    )
    bank = connected.read_bank(d, json.loads(payload))
    require(bank == report["output"], "wrong capture, read offset or margin")
    for pins, level in zip(d["pins"]["leaves"], report["levels"], strict=True):
        require(
            level["count"] == len(pins)
            and level["min_low_gap_ps"] > 0
            and min(level["min_data_peak_v"], level["min_fast_peak_v"]) >= 0.9 * connected.VDD
            and level["max_inactive_v"] < 0.5 * connected.VDD,
            "bad internal pulse",
        )
    require(len(report["overlap"]) == words - 1, "missing handoff")
    for j, wave in enumerate(report["overlap"], 1):
        first, last = wave["input_span_ps"]
        witness = wave["witness"]
        require(
            wave["new_launch"] == j
            and 0 < wave["old_arithmetic_high"] <= wave["old_gates_high"]
            and witness["rise_ps"] < first <= last < witness["fall_ps"]
            and wave["before_first_old_output_ps"] > 0,
            "no overlapping waves",
        )
    failures = {}
    if not bank["passed"]:
        failures["capture"] = "negative local margin"
    if not report["launch"]["passed"]:
        failures["launch"] = "negative latch or TX margin"
    require(
        failures == report["failures"] and report["passed"] == (not failures),
        "incorrect timing decision",
    )
    return bank


if __name__ == "__main__":
    stream = json.loads((HERE / "fanout.json").read_bytes())
    for kind in PHASE:
        info = verify_replay(stream, json.loads((HERE / f"{kind}.json").read_bytes()), kind)
        print(kind, "bank replay", info["margin_ps"])
    for name, pins in (("inset", "pins"), ("tail3", "tail3-pins")):
        report = json.loads((HERE / f"{name}.json").read_bytes())
        payload = (HERE / f"{pins}.json").read_bytes()
        output = verify_connected(report, payload)
        print(name, "PASS" if report["passed"] else report["failures"], output["margin_ps"])
        if name == "tail3":
            require(report["passed"], "restored tile failed")
            print("pipe2d parity (µm²)", parity(report))
            fine = precision.verify(
                report, json.loads(payload), json.loads((HERE / "precision.json").read_bytes())
            )
            require(fine["passed"], "fine-step receiver failed")
            print("1 ps receiver replay", fine["margin_ps"])

    for name in ("routed-initial", "routed-early", "routed", "tight"):
        report = json.loads((HERE / f"{name}.json").read_bytes())
        bank = routed.verify(report, (HERE / f"{name}-pins.json").read_bytes())
        require(report["passed"] == (name != "routed-initial"), "different routed boundary result")
        print(name, "PASS" if report["passed"] else report["failures"], bank["margin_ps"])
    for name in ("registered-dot-early", "registered-dot", "registered-tile-640", "registered-tile"):
        row = registered.verify(name)
        require(
            row["passed"] == (name in ("registered-dot", "registered-tile")),
            "changed registered verdict",
        )
        print(name, "PASS" if row["passed"] else row["errors"], row["output"]["margin_ps"])
    row = registered.verify("registered-tile-stress")
    guards = stress.verify(row, registered.read(HERE / "registered-tile-stress-guards.json"))
    require(
        not row["passed"] and row["errors"] == {"data_overlap": 4, "sink_overlap": 8},
        "changed registered stress verdict",
    )
    print("registered-tile-stress", row["errors"], guards)
