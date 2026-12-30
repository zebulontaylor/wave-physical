"""Measure the active clock phase at every HD driver and sink, including negative stages."""

from hashlib import sha256
import json
from pathlib import Path
import re

from surfing.registered_pvt import limits
from surfing.root_drive.drive import clocks
from surfing.tile.measure import span

PINS = dict(clkbuf_4="A", clkinv_2="A", clkinv_4="A", dlxtn_1="GATE_N", dfxtp_1="CLK")
STAGES = dict(
    root="clk",
    launch=r"lc\d+",
    spine_root=r"sp\d+_0",
    spine_inv=r"sp\d+_1",
    spine=r"spine\d+",
    capture_root=r"caproot\d+",
    capture_inv=r"cap\d+_\d+b",
    capture=r"cap\d+_\d+",
)


def extract(directory, corner):
    """Get nominal clock pin loads and conservative transition limits from pinned HD Liberty."""
    ref = limits.SOURCES[corner]
    raw = (directory / ref["file"]).read_bytes()
    if sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("different HD Liberty")
    text = raw.decode()
    cap, load, transitions = {}, {}, []
    for kind, pin in PINS.items():
        cell = text.split(f'cell ("sky130_fd_sc_hd__{kind}") {{', 1)[1].split("    cell (", 1)[0]
        block = cell.split(f'pin ("{pin}") {{', 1)[1].split("}", 1)[0]
        cap[kind] = round(1000 * float(re.search(r"\bcapacitance : ([\d.]+)", block)[1]), 3)
        transitions.extend(1000 * float(v) for v in re.findall(r"max_transition : ([\d.]+)", cell))
        if kind.startswith("clk"):
            load[kind] = round(1000 * float(re.search(r"max_capacitance : ([\d.]+)", cell)[1]), 3)
    return dict(sha256=ref["sha256"], pin_ff=cap, limit_ff=load, max_slew_ps=round(min(transitions), 3))


def paths(graph, names, route):
    """Retain the endpoint names and loads of the actual connected clock paths."""
    rc = json.loads((Path(route) / "rc.json").read_bytes()) if route is not None else None
    stages = {key: [] for key in STAGES}
    for net, pins in sorted(graph["nets"].items()):
        key = next((k for k, pattern in STAGES.items() if re.fullmatch(pattern, net)), None)
        if not key:
            continue
        sinks = {}
        for pin, role in pins.items():
            if role == "output":
                driver = None if net == "clk" else graph["cells"][pin.split(":")[0]][0]
                continue
            cell, port = pin.split(":")
            kind = graph["cells"][cell][0]
            if (key == "spine" and kind not in ("inv", "surf_tap")) or (
                key != "spine" and PINS.get(kind) != port
            ):
                raise ValueError(f"unexpected clock load {pin}")
            sinks[names[pin]] = kind
        wire = rc[net]["cap_ff"] if rc is not None else 2 * len(sinks)
        stages[key].append(dict(net=net, driver=driver, sinks=sinks, wire_ff=wire))
    if not all(stages.values()):
        raise ValueError("missing clock stage")
    return stages


def measure(d, time, volts):
    """All skew comparisons use matching edges of the same launch."""
    corner = d["corner"]
    technology = json.loads(Path(__file__).with_name("clock_limits.json").read_bytes())[corner]
    if technology["sha256"] != limits.SOURCES[corner]["sha256"]:
        raise ValueError("different corner Liberty")
    cap = technology["pin_ff"]
    groups, failures = {}, {}
    for name, rows in d["clock_paths"].items():
        (driver,) = {r["driver"] for r in rows}
        limit = technology["limit_ff"].get(driver)
        low = name.endswith("_inv")
        pins = [p for r in rows for p in r["sinks"]]
        loads = [r["wire_ff"] + sum(cap.get(k, 0) for k in r["sinks"].values()) for r in rows]
        group = dict(
            driver=driver,
            active_low=low,
            wire_ff=span([r["wire_ff"] for r in rows]),
            known_load_ff=span(loads),
            limit_ff=limit,
            custom_pins=sum(k not in cap for r in rows for k in r["sinks"].values()),
        )
        if limit is not None and max(loads) > limit:
            failures[name] = "load exceeds Liberty"
        for port, signals in (("drivers", [r["net"] for r in rows]), ("sinks", pins)):
            try:
                waves = {p: [d["supply_v"] - v for v in volts[p]] for p in signals} if low else volts
                result = clocks(d, time, waves, signals)
                group[port] = result
                if (
                    result["bad_crossings"]
                    or max(result["rise_slew_ps"] + result["fall_slew_ps"]) > technology["max_slew_ps"]
                ):
                    failures[f"{name}/{port}"] = "bad crossings or transition"
            except (ValueError, KeyError) as exc:
                failures[f"{name}/{port}"] = str(exc)
        groups[name] = group
    return dict(groups=groups, limits=technology, failures=failures, passed=not failures)
