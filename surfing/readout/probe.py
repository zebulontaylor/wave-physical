"""Screen data phase on the routed launch circuits before simulating the whole tile."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import registered as full, liberty
from surfing.tile import trace


def selected(instance):
    """Preserve actual latch clocks, first taps and leaf trees, transmitters and drivers."""
    return re.fullmatch(
        r"x(?:l|lc|boost|db|inv|spine|tx)\d*|x(?:k\d_)?(?:sp[01]|caproot[013]|cappa)"
        r"|xb\d_(?:[01]|neg[0-3]|clk[1-3]|end0)|(?:x|cpad)p\d_0_\w+",
        instance,
    )


def pilot(route, period=640, high=303, phase=-150):
    g, d, devices = full.source(route)
    names, lines = full.terminals(g, devices)
    rc, stats = full.extracted(route, g, names)
    data = [line for name, line in zip(devices, lines, strict=True) if selected(name)]
    used = {n for instance, (_, pins) in g["cells"].items() if selected(instance) for n in pins.values()}
    # Keep the whole distributed network on every selected net. Coupling to
    # omitted logic sees ground. This is a phase screen, never a timing verdict.
    nodes = {names[p] for n in used for p in g["nets"][n]}
    rr = [line for line in rc if line.startswith("R")]
    while True:
        more = {
            n for line in rr for a, b in [line.split()[1:3]] if a in nodes or b in nodes for n in (a, b)
        }
        if more <= nodes:
            break
        nodes.update(more)
    kept = []
    for line in rc:
        tag, a, b, value = line.split()
        if a in nodes or b in nodes:
            if tag.startswith("R") and not (a in nodes and b in nodes):
                raise ValueError("truncated resistance")
            kept.append(" ".join((tag, a if a in nodes else "0", b if b in nodes else "0", value)))
    for n in used:
        if n == "clk" or n.startswith("ext"):
            continue
        (source,) = [p for p, k in g["nets"][n].items() if k == "output"]
        if not selected(source.split(":")[0]):
            raise ValueError(f"floating selected net {n}")
    inputs = 64 if d["name"] == "tile" else 32
    words = [0, (1 << inputs) - 1, 0]
    stop = 200 + 3 * period + 500
    watch = sorted(
        n
        for n in nodes
        if re.fullmatch(
            r"clk|f\d+|lat\d+|d\d+|pin_xl\d+_(?:gate_n|d)|pin_xtx\d+_d|pin_xb\d_(?:0_a|neg0_in)", n
        )
    )
    header = d["deck"].split("Vclk ", 1)[0].splitlines()
    deck = header + full.stimulus_lines(words, period, high, phase, inputs, 0) + data + kept
    for i in range(0, len(watch), 24):
        deck.append(".save " + " ".join(f"v({v})" for v in watch[i : i + 24]))
    deck.extend([".control", "set num_threads=1", ".endc", f".tran 5p {stop}p 0 5p", ".end", ""])
    roots = [n for n in watch if n.startswith("pin_xb")]
    return dict(
        d,
        annotation=stats,
        source=dict(d["source"], words=words, period_ps=period, stop_ps=stop),
        data_offset_ps=phase,
        high_ps=high,
        roots=roots,
        deck="\n".join(deck),
        selected=len(data),
    )


def collect(d, dest):
    if (dest / "run.sp").read_text() != d["deck"]:
        raise ValueError("different probe deck")
    raw = dest / "trace.raw"
    t, s = trace.read_raw(raw, d["source"]["stop_ps"])
    observed, witness = full.arrival(d, t, s)
    result = dict(
        route=d["annotation"]["route"],
        period_ps=d["source"]["period_ps"],
        high_ps=d["high_ps"],
        phase_ps=d["data_offset_ps"],
        selected=d["selected"],
        spef_sha256=d["annotation"]["spef_sha256"],
        deck_sha256=full.replay.digest(d["deck"].encode()),
        samples_sha256=trace.payload_sha256(raw),
        observed=observed,
        witness=witness,
        launch=liberty.launch(observed),
    )
    if d.get("capture_clocks"):
        from surfing.registered_pvt import run as pvt

        clocks = pvt.clock_rows(d, t, s)
        result["clocks"] = clocks
        result["capture"] = pvt.clock_screen("tt", result["period_ps"], clocks)
    (dest / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("route", type=Path)
    p.add_argument("work", type=Path)
    p.add_argument("--period", type=int, default=640)
    p.add_argument("--high", type=int, default=303)
    p.add_argument("--phase", type=int, default=-150)
    p.add_argument(
        "--boundary", action="store_true", help="include all tile capture branches at static D"
    )
    p.add_argument("--simulate", action="store_true")
    a = p.parse_args()
    if a.boundary:
        from surfing.root_drive.drive import boundary

        d = boundary(a.route, a.period, a.high, a.phase)
    else:
        d = pilot(a.route, a.period, a.high, a.phase)
    print(d["selected"], flush=True)
    if a.simulate:
        full.simulate(d, a.work)
    result = collect(d, a.work)
    print(result["launch"], result.get("capture"))
    raise SystemExit(
        int(not result["launch"]["passed"] or not result.get("capture", {"passed": True})["passed"])
    )
