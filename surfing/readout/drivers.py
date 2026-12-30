"""Compare candidate launch paths against two generated transmitters and a wire load."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.compact import launch
from surfing.layout.deck import shared
from surfing.readout import replay
from surfing.reference import hd
from surfing.reference.measure import band
from surfing.sync.check import slews
from surfing.tile import run, trace
from surfing.tile.measure import span

LOADS = [8, 20, 35, 45, 60, 80, 95, 110]
OFFSET = -165


def deck():
    offset = OFFSET
    lines = """Connected SKY130 dot4
.option scale=1u klu
.temp 25
.param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0
.include "models.spice"
.include "and.spice"
.include "tight.spice"
.include "narrow.spice"
Vdd vdd 0 1.8
.include "hd.spice"
.include "latch.spice"
""".splitlines()
    lines += [
        "Vclk clk 0 PULSE(0 1.8 160p 80p 80p 223p 640p 3)",
        "Vfast fast 0 PULSE(0 1.8 594p 80p 80p 238p 640p 3)",
        ".save v(fast) v(clk)",
    ]
    for arm in range(4):
        lines.extend(
            [f"Xlc{arm} clk 0 0 vdd vdd lc{arm} clkbuf_4", f"Clc{arm} lc{arm} 0 6f", f".save v(lc{arm})"]
        )
        for j, c in enumerate(LOADS):
            k = 8 * arm + j
            lines += [
                launch.drive_word([0, 1, 0], 0, [200, 840, 1480], offset, 80, 1.8).replace(
                    "ext0", f"ext{k}"
                )
            ]
            if arm % 2 == 0:
                source = f"ext{k}"
            else:
                source = f"neg{k}"
                lines += [f"Xi{k} ext{k} 0 0 vdd vdd neg{k} clkinv_4", f"Ci{k} neg{k} 0 2f"]
            lines += [
                f"Xl{k} {source} lc{arm} 0 0 vdd vdd lat{k} dlxtn_1",
                f"Cl{k} lat{k} 0 2f",
                f".save v({source}) v(pin{k})",
            ]
            drive = f"lat{k}"
            if arm % 2 == 0:
                lines += [f"Xpre{k} lat{k} 0 0 vdd vdd pre{k} clkinv_2", f"Cpre{k} pre{k} 0 2f"]
                drive = f"pre{k}"
            for x in range(1 + arm // 2):
                lines += [f"Xdrive{k}_{x} {drive} 0 0 vdd vdd d{k} bufinv_16"]
            lines += [
                f"Cnear{k} d{k} 0 {2+c/2}f",
                f"Rwire{k} d{k} pin{k} 150",
                f"Cfar{k} pin{k} 0 {c/2}f",
            ]
            for n in range(2):
                lines += [f"Xtx{k}_{n} pin{k} fast t{k}_{n}0 f{k}_{n}0 t{k}_{n}1 f{k}_{n}1 vdd surf_tx2"]
    lines += [
        ".control",
        "set num_threads=1",
        "tran 3p 2350p 0 3p",
        "write trace.raw all",
        "quit",
        ".endc",
        ".end",
        "",
    ]
    return "\n".join(lines)


def simulate(work):
    work.mkdir(parents=True)
    hd.stage(work, "tt")
    (work / "latch.spice").write_text(launch.latch())
    for file in ("tight.spice", "narrow.spice"):
        (work / file).write_text(shared((replay.HERE.parent / "autocell" / file).read_text()))
    (work / "run.sp").write_text(deck())
    run.simulate(work)


def measure(work):
    reference = json.loads((replay.HERE / "tight.json").read_bytes())
    models = {f.name: hd.digest(f) for f in work.glob("*.spice")}
    if models != reference["includes_sha256"] or (work / "run.sp").read_text() != deck():
        raise ValueError("different load fixture")
    t, s = trace.read_raw(work / "trace.raw", 2350)
    pulse = trace.edges(t, s["fast"], 0.18)
    if pulse["rise_ps"] != [602, 1242, 1882] or pulse["fall_ps"] != [984, 1624, 2264]:
        raise ValueError("wrong launch pulse")
    arms = []
    for arm in range(4):
        lead, trail, pre, post, source_slew = [], [], [], [], []
        clock = f"lc{arm}"
        edges = trace.edges(t, s[clock], 0.9)
        slope = slews(t, s[clock], 1.8)
        low = [r - f for r, f in zip(edges["rise_ps"][1:], edges["fall_ps"][:-1], strict=True)]
        rows = []
        for j, c in enumerate(LOADS):
            k = 8 * arm + j
            src = f"neg{k}" if arm % 2 else f"ext{k}"
            source_slew.extend(slews(t, s[src], 1.8))
            pin = s[f"pin{k}"]
            rise, fall = trace.edges(t, pin, 0.18), trace.edges(t, pin, 1.62)
            for want, cl, r, f in zip(
                [0, 1, 0], edges["rise_ps"], pulse["rise_ps"], pulse["fall_ps"], strict=True
            ):
                held, a, b = band(t, s[src], cl, 1.8)
                value, x, y = band(t, pin, (r + f) / 2, 1.8)
                if held != want ^ (arm % 2) or value != want:
                    raise ValueError("bad launch")
                pre.append(cl - a)
                post.append(b - cl)
                lead.append(r - x)
                trail.append(y - f)
            rows.append(
                dict(
                    load_ff=c,
                    rise_ps=span([rise["rise_ps"][0] - 840, fall["rise_ps"][0] - 840]),
                    fall_ps=span([fall["fall_ps"][0] - 1480, rise["fall_ps"][0] - 1480]),
                    slew_ps=span(slews(t, pin, 1.8)),
                    lead_ps=round(min(lead[-3:]), 3),
                    trail_ps=round(min(trail[-3:]), 3),
                )
            )
        observations = dict(
            rise_slew=span(slope[:3]),
            fall_slew=span(slope[3:]),
            data_slew=span(source_slew),
            low=span(low),
            ext_pre=span(pre),
            ext_post=span(post),
            tx_pre=span(lead),
            tx_post=span(trail),
        )
        arms.append(
            dict(
                invert_before_latch=bool(arm % 2),
                drivers=1 + arm // 2,
                observed=observations,
                checks=launch.qualify(observations),
                loads=rows,
            )
        )
    return dict(
        offset_ps=OFFSET,
        deck_sha256=replay.digest(deck().encode()),
        includes_sha256=models,
        samples_sha256=trace.payload_sha256(work / "trace.raw"),
        arms=arms,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    if args.simulate:
        simulate(args.work)
    result = measure(args.work)
    (args.work / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    for arm in result["arms"]:
        print(arm["invert_before_latch"], arm["drivers"], arm["checks"]["slack_ps"])
