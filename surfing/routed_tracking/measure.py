"""Archive sign-coded pulse crossings from the physical pin and driver nodes."""

import json
import sys
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.extracted.check import gate_inputs
from surfing.routed_tracking import fixture
from surfing.tile.trace import edges, events, read_raw

REF = fixture.dot.HERE / "evidence/tight640_coupled.json"
READ_PS = 1920


def path(case, root=fixture.HERE / "evidence"):
    return root / f"{case}.json"


def packed(d, t, v):
    """Positive fs for the true rail, negative fs for the false rail."""
    marks = {n: edges(t, x, d["supply_v"] / 2) for n, x in v.items() if n != "i(vdd)"}

    def encode(pair):
        return [round(x * 1000) * (2 * b - 1) for x, w, b in events(pair, marks)]

    g, pins = d["graph"], d["pins"]
    drivers = [encode((f"t{i}", f"n{i}")) for i in range(len(g["inputs"]) + len(g["nodes"]))]
    inputs = [encode(pair) for n in g["nodes"] for _, pair in gate_inputs(n)]
    receivers = [encode((f"pin_xrx{i}_one", f"pin_xrx{i}_zero")) for i in range(len(pins["q"]))]
    leaves = {
        pin: [round(x * 1000) for x in marks[pin]["rise_ps"]]
        for bank in pins["leaves"]
        for pin in bank
    }
    probes = ["clk", "pin_xb0_neg0_in", "pin_xb0_0_a", *pins["spines"][0], *pins["q"]]
    if "injection" in v:
        probes.append("injection")
    return {
        "rise_fs": {"drivers": drivers, "inputs": inputs, "receivers": receivers, "leaves": leaves},
        "crossings": {pin: marks[pin] for pin in probes},
        "launch_tap_range_v": [round(x(v[d["roots"][0]]), 6) for x in (min, max)],
    }


def measure(case, folder, route=fixture.ROUTE):
    d = fixture.design(case, route)
    r = fixture.dot.measure(d, folder)
    ref = json.loads(REF.read_bytes())
    if any(
        r[k] != ref[k] for k in ("annotation", "source", "step_ps", "temperature_c", "supply_v")
    ):
        raise ValueError("Circuit differs from the TT640 control")
    for name, digest in ref["includes_sha256"].items():
        if name == "tight.spice" and case.startswith("no_boost_"):
            continue
        if r["includes_sha256"][name] != digest:
            raise ValueError(f"Changed library {name}")
    if case == "base" and r["deck_sha256"] != ref["deck_sha256"]:
        raise ValueError("Not the published circuit")
    keys = (
        "verdict",
        "errors",
        "source",
        "ngspice",
        "samples_sha256",
        "deck_sha256",
        "annotation",
        "timing",
        "step_ps",
        "temperature_c",
        "corner",
        "supply_v",
        "data_offset_ps",
        "includes_sha256",
        "quality",
        "launch",
        "common_q_bands_ps",
        "guarded_read_ps",
        "coverage",
        "data_extrema",
    )
    result = {k: r[k] for k in keys}
    result["tx_lead_ps"] = [row["tx"]["lead_rx_ps"] for row in r["handoffs"] if "tx" in row]
    result.update(
        case=case,
        root_shift_ps=fixture.SHIFTS.get(case.removeprefix("no_boost_"), 0),
        clamped=(
            [n["id"] for n in fixture.cone(d["graph"])] if case.startswith("no_boost_") else []
        ),
        reads=[
            row
            for row in r["read_trials"]
            if row["delay_ps"] in (READ_PS - 20, READ_PS, READ_PS + 20)
        ],
    )
    bounds = [(READ_PS - a, b - READ_PS) for a, b in r["common_q_bands_ps"] if a <= READ_PS <= b]
    if bounds:
        (result["guard_ps"],) = bounds
    if r["errors"]:
        result["first"] = {k: v for k, v in r["audit_at_2t"]["first"].items() if k != "q"}
    t, v = read_raw(folder / "trace.raw", d["source"]["stop_ps"])
    result.update(packed(d, t, v))
    return result


def save(case, folder, dest):
    result = measure(case, folder)
    dest.parent.mkdir(exist_ok=True, parents=True)
    dest.write_text(json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n")
    print(case, result["verdict"], result.get("guard_ps"), result["errors"], flush=True)


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("cases", nargs="+", choices=fixture.CASES)
    p.add_argument("--scratch", type=Path, default=fixture.SCRATCH)
    p.add_argument("--out", type=Path, default=fixture.SCRATCH)
    p.add_argument("--simulate", action="store_true")
    args = p.parse_args()
    for case in args.cases:
        if args.simulate:
            fixture.simulate(case, args.scratch)
        save(case, args.scratch / case, path(case, args.out))
