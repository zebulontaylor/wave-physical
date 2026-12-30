"""Measure an early capture tree using one or two branches per first buffer."""

from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import registered as reg
from surfing.reference import hd

CASES = ((2, 5.19), (2, 7.11), (1, 0.5), (1, 1), (1, 1.5), (1, 2))
PHASES = {"tt": (640, 303, 2), "ff": (420, 200, 2), "ss": (3290, 1560, 5)}


def deck(corner="tt", loaded=False):
    period, high, step = PHASES[corner]
    stop = 710 + 3 * period
    supply, temp, _, _ = reg.connected.run.CORNERS[corner]
    lines = [
        f"Capture clock fanout at {corner.upper()}",
        ".option scale=1u klu",
        f".temp {temp}",
        ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
        '.include "models.spice"',
        '.include "hd.spice"',
        f"Vdd vdd 0 {supply}",
        f"Vclk clk 0 PULSE(0 {supply} 160p 80p 80p {high-80}p {period}p 3)",
        ".save v(clk)",
    ]
    for i, (branches, load) in enumerate(CASES):
        lines.extend([f"Xroot{i} clk 0 0 vdd vdd root{i} clkbuf_4", f"Croot{i} root{i} 0 {load}f"])
        for j in range(branches):
            tag = f"{i}_{j}"
            lines.extend(
                [
                    f"Xb{tag} root{i} 0 0 vdd vdd b{tag} clkinv_4",
                    f"Cb{tag} b{tag} 0 0.19f",
                    f"Xc{tag} b{tag} 0 0 vdd vdd c{tag} clkinv_4",
                    f"Cc{tag} c{tag} 0 0.30f",
                    f".save v(c{tag})",
                ]
            )
            if loaded and branches == 1:
                lines.append(f"Xload{tag} c{tag} 0 0 vdd vdd spare{tag} clkinv_2")
            for k in range(2):
                lines.extend(
                    [
                        f"Xff{tag}_{k} c{tag} 0 0 0 vdd vdd out{tag}_{k} dfxtp_1",
                        f"Cff{tag}_{k} out{tag}_{k} 0 8f",
                    ]
                )
    lines.extend(
        [".control", "set num_threads=1", ".endc", f".tran {step}p {stop}p 0 {step}p", ".end", ""]
    )
    return "\n".join(lines)


def measure(work, corner="tt", loaded=False):
    period, high, step = PHASES[corner]
    supply = reg.connected.run.CORNERS[corner][0]
    if (work / "run.sp").read_text() != deck(corner, loaded):
        raise ValueError("different clock fixture")
    t, s = reg.trace.read_raw(work / "trace.raw", 710 + 3 * period)
    roots = reg.trace.edges(t, s["clk"], supply / 2)["rise_ps"]
    if roots != [200 + period * i for i in range(3)]:
        raise ValueError("wrong source")
    rows = []
    for i, (count, load) in enumerate(CASES):
        slopes, delays, high, low = [], [], [], []
        for j in range(count):
            pin = s[f"c{i}_{j}"]
            slopes.extend(reg.slews(t, pin, supply))
            e = reg.trace.edges(t, pin, supply / 2)
            delays.extend(a - b for a, b in zip(e["rise_ps"], roots, strict=True))
            high.extend(reg.trace.widths(e))
            low.extend(a - b for a, b in zip(e["rise_ps"][1:], e["fall_ps"][:-1], strict=True))
        rows.append(
            dict(
                branches=count,
                wire_ff=load,
                delay_ps=reg.span(delays),
                high_ps=reg.span(high),
                low_ps=reg.span(low),
                slew_ps=reg.span(slopes),
            )
        )
    return dict(
        deck_sha256=reg.replay.digest(deck(corner, loaded).encode()),
        samples_sha256=reg.trace.payload_sha256(work / "trace.raw"),
        models={name: hd.digest(work / name) for name in ("models.spice", "hd.spice")},
        rows=rows,
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    p.add_argument("--corner", choices=PHASES, default="tt")
    p.add_argument("--loaded", action="store_true", help="add a clkinv_2 to each split leaf")
    p.add_argument("--simulate", action="store_true")
    a = p.parse_args()
    if a.simulate:
        a.work.mkdir(parents=True)
        hd.stage(a.work, a.corner)
        (a.work / "run.sp").write_text(deck(a.corner, a.loaded))
        reg.dot.simulate(a.work)
    print(json.dumps(measure(a.work, a.corner, a.loaded), indent=2))
