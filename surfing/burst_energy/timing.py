"""Check all timing leaves and loaded DFF clocks in the timing-only experiment."""

import gzip
import json
import re
from hashlib import sha256

from surfing.burst_energy import audit
from surfing.burst_energy.spine import STOP, TRIAL
from surfing.readout import liberty
from surfing.readout import registered as reg
from surfing.root_drive import drive
from surfing.tile import trace
from surfing.tile.measure import span

GROUPS = {
    "root": ["clk"],
    "port": ["port_clk"],
    "first": audit.PINS,
    "launch_latches": [f"pin_xl{i}_gate_n" for i in range(32)],
    "early": [f"pin_xout{i}_clk" for i in range(7)],
    "late": [f"pin_xout{i}_clk" for i in range(7, 10)],
    "branch": ["sp0", "pin_xsp1_a"],
    "spine": ["spine"],
    "taps": [f"b0_{i}" for i in range(12)],
    "transmit": [f"f{i}" for i in range(0, 64, 2)],
    "assist": [f"f{i}" for i in range(64, 306)],
}
SHORT = {"branch", "spine", "taps", "transmit", "assist"}
DFF = GROUPS["early"] + GROUPS["late"]


def groups(gated):
    return GROUPS | ({"permit": ["permit"], "nand": ["sp0n"]} if gated else {})


def collect(d, path, out):
    t, s = drive.samples(d, path)
    if not (path / "run.log").read_text().count(f"No. of Data Rows : {len(t)}"):
        raise ValueError("sample count")
    gated = path.name == "gated"
    pulses = {
        p: audit.events(t, s[p], p in audit.INVERSE) for group in groups(gated).values() for p in group
    }
    # The width tables use clock slew. D is tied low and has no active transition.
    slews = {p: [round(x, 3) for x in reg.slews(t, s[p], TRIAL.supply)] for p in DFF}
    pins = json.dumps({"edges": pulses, "slew_ps": slews}, separators=(",", ":")).encode()
    iv = audit.currents(t, s, gated)
    out.mkdir(parents=True, exist_ok=True)
    (out / (path.name + ".pins.json.gz")).write_bytes(gzip.compress(pins, mtime=0))
    (out / (path.name + ".iv.gz")).write_bytes(gzip.compress(iv, mtime=0))
    with (path / "trace.raw").open("rb") as stream:
        version = re.search(rb"ngspice-[\d.]+", stream.read(512))[0].decode()
    return {
        "ngspice": version,
        "includes_sha256": {p.name: reg.hd.digest(p) for p in sorted(path.glob("*.spice"))},
        "deck_sha256": reg.hd.digest(path / "run.sp"),
        "samples_sha256": trace.payload_sha256(path / "trace.raw"),
        "iv_sha256": sha256(iv).hexdigest(),
        "pins_sha256": sha256(pins).hexdigest(),
    }


def inspect(pins, gated):
    e = pins["edges"]
    info = {}
    for group, names in groups(gated).items():
        count = 2 if gated and group in SHORT | {"nand"} else 1 if group == "permit" else 5
        for pin in names:
            audit.validate_edges(e[pin], [TRIAL.origin] * count, group != "permit", pin, STOP)
        if group in ("permit", "nand"):
            continue
        intervals = [e[pin]["50"] for pin in names]
        high = [b - a for rises, falls in intervals for a, b in zip(rises, falls, strict=True)]
        low = [b - a for rises, falls in intervals for a, b in zip(falls[:-1], rises[1:], strict=True)]
        entry = info[group] = {
            "pins": len(names),
            "pulses_each": count,
            "high_ps": span(high),
            "low_ps": span(low),
        }
        if group not in ("taps", "assist"):
            # The taps and their logic loads are deliberately staggered.
            marks = list(zip(*(pair[0] for pair in intervals), strict=True))
            entry["skew_ps"] = span([max(v) - min(v) for v in marks])
            delay = [
                a - b for r in intervals for a, b in zip(r[0], e["clk"]["50"][0][:count], strict=True)
            ]
            entry["delay_ps"] = span(delay)
    if info["branch"]["delay_ps"][1] >= 640 or info["transmit"]["delay_ps"][1] >= 1280:
        raise ValueError("missed an early launch")
    slew = pins["slew_ps"]
    if set(slew) != set(DFF) or any(len(slew[pin]) != 10 for pin in DFF):
        raise ValueError("DFF slew coverage")
    clocks = span([x for arr in slew.values() for x in arr])
    limits = liberty.capture([10, 80], clocks)
    margins = {
        k: round(min(info[g][k + "_ps"][0] for g in ("early", "late")) - limits[k], 3)
        for k in ("high", "low")
    }
    result = {"groups": info, "capture_clock_slew_ps": clocks, "capture_width_slack_ps": margins}
    if gated:
        result["permit_margin_ps"] = audit.permit_margins(e["pin_xsp0_a"], e["permit"])
        if min(result["permit_margin_ps"].values()) < 26:
            raise ValueError("permit guard failed")
    if min(margins.values()) < 0:
        raise ValueError("DFF clock-width failure")
    return result


def compare(folder, cases, fixture):
    rows, events = {}, {}
    saved = audit.HERE.parent / "root_drive/dot.json"
    reference = json.loads(saved.read_bytes())
    if any(fixture[k] != reference["annotation"][k] for k in ("spef_sha256", "graph_sha256")):
        raise ValueError("wrong source route")
    for name in ("original", "gated"):
        gated = name == "gated"
        row = cases[name]
        pins = gzip.decompress((folder / (name + ".pins.json.gz")).read_bytes())
        current = gzip.decompress((folder / (name + ".iv.gz")).read_bytes())
        if (
            row["pins_sha256"] != sha256(pins).hexdigest()
            or row["iv_sha256"] != sha256(current).hexdigest()
            or row["includes_sha256"] != reference["includes_sha256"]
            or row["ngspice"] != cases["original"]["ngspice"]
        ):
            raise ValueError("different models or waveforms")
        power = audit.charge(current, gated, STOP, TRIAL.step)
        details = json.loads(pins)
        rows[name] = dict(row, power=power, **inspect(details, gated))
        events[name] = details["edges"]
    change = {}
    for group, names in GROUPS.items():
        by_pin = []
        for pin in names:
            original, new = (events[key][pin]["50"][0] for key in ("original", "gated"))
            by_pin.extend(b - a for a, b in zip(original[: len(new)], new, strict=True))
        change[group] = span(by_pin)
    before, after = (rows[name]["power"]["supply_energy_pj"] for name in ("original", "gated"))
    return {
        "fixture": fixture,
        "stop_ps": STOP,
        "step_ps": TRIAL.step,
        "supply_v": TRIAL.supply,
        "cases": rows,
        "rise_change_ps": change,
        "saved_pj": round(before - after, 6),
        "saved_percent": round((1 - after / before) * 100, 4),
    }


def verify(folder=audit.HERE / "timing"):
    report = json.loads((folder / "results.json").read_bytes())
    if compare(folder, report["cases"], report["fixture"]) != report:
        raise ValueError("different clock network replay")
    return report


if __name__ == "__main__":
    print(verify()["saved_pj"])
