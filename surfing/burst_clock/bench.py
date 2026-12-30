"""Characterize a SKY130 burst generator on the extracted dot4_reg root clock load."""

import os
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from surfing.burst_clock.generator import DEFAULT_TRIM, Trim, burst
from surfing.compact import launch
from surfing.reference import hd
from surfing.root_drive import drive
from surfing.tile import trace

PERIOD = 6200
START = 700
ROOT = Path(__file__).resolve().parents[2] / "build/surfing/registered_route/dot4_reg"


@dataclass(frozen=True)
class Trial:
    # R keeps request high in reset. I pulses request outside the sampling
    # aperture. A samples a request and drops it again during the high phase.
    slots: str = "A"
    ramp: int = 100
    high: int = 380
    step: int = 2
    pre: int = 350
    post: int = 100
    supply: float = 1.8
    trim: Trim = DEFAULT_TRIM
    wire_ohm: int = 0
    reset_pre: int = 600
    request_ramp: int = 80
    origin: int = START
    hold_request: bool = False
    count: int = 5

    def roots(self):
        return [self.origin + PERIOD * i for i in range(len(self.slots))]

    def stop(self):
        return len(self.slots) * PERIOD


def stimuli(trial):
    """Use only the CPU clock and synchronous request and reset inputs."""
    v = trial.supply
    events = {"slow_clk": [], "request": [], "reset": []}
    for slot, root in zip(trial.slots, trial.roots(), strict=True):
        if slot not in "RAI":
            raise ValueError(slot)
        events["slow_clk"] += [(root, 1), (root + trial.high, 0)]
        events["reset"].append((root - trial.reset_pre, int(slot == "R")))
        req = int(slot != "I")
        events["request"].append((root - trial.pre, req))
        if not trial.hold_request:
            events["request"].append((root + trial.post, 1 - req))
    for pin, points in events.items():
        value = int(pin == "reset")
        terms = ["0", f"{v * value:g}"]
        half = {"slow_clk": trial.ramp, "request": trial.request_ramp, "reset": 80}[pin] / 2
        for t, bit in points:
            if value != bit:
                terms += [f"{t - half:g}p", f"{v * value:g}", f"{t + half:g}p", f"{v * bit:g}"]
                value = bit
        yield f"V{pin} {pin} 0 PWL({' '.join(terms)})"


@lru_cache
def root_load(route=ROOT):
    """Reuse the root-drive screen's transistor stages and both levels of RC."""
    data = drive.attach(drive.screen(route, 640, 329), 1, 211)
    body = data["deck"].split("Vclear ", 1)[1].splitlines()[1:]
    return body[: body.index(".control")], data["annotation"]["clock"]


def generator(trial):
    """When requested, split internal loads equally across a wire resistor."""
    for line in burst(trial.trim, count=trial.count):
        if not trial.wire_ohm:
            yield line
            continue
        parts = line.split()
        if line.startswith("X") and parts[-2] not in ("clk", "select"):
            parts[-2] += "_driver"
            yield " ".join(parts)
        elif line.startswith("C"):
            cap, net, _, load = parts
            half = float(load[:-1]) / 2
            yield f"{cap} {net} 0 {half:g}f"
            yield f"R{net} {net} {net}_driver {trial.wire_ohm}"
            yield f"{cap}_driver {net}_driver 0 {half:g}f"
        else:
            yield line


def deck(trial):
    lines, _ = root_load()
    return "\n".join(
        [
            "SKY130 HD local burst feeding dot4_reg",
            ".option scale=1u klu",
            ".temp 25",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"',
            '.include "hd.spice"',
            '.include "latch.spice"',
            f"Vdd vdd 0 {trial.supply:g}",
            *stimuli(trial),
            *generator(trial),
            *lines,
            "Cselect select 0 2f",
            "Cclock clk 0 1f",
            "Xsel0 select 0 0 vdd vdd sel0 clkinv_2",
            "Xsel1 select 0 0 vdd vdd sel1 clkinv_2",
            "Xsample clk 0 0 vdd vdd sample clkinv_2",
            "Csel0 sel0 0 12f",
            "Csel1 sel1 0 12f",
            "Csample sample 0 12f",
            ".save v(slow_clk) v(request) v(reset) v(select) v(burst_amps)",
            ".save v(burst_en) v(burst_enq) v(burst_g) v(burst_set_n) v(burst_clr_n)",
            ".control",
            "set num_threads=1",
            ".endc",
            f".tran {trial.step}p {trial.stop()}p 0 {trial.step}p",
            ".end",
            "",
        ]
    )


def simulate(dest, trial, *, source=None):
    dest.mkdir(parents=True, exist_ok=False)
    hd.stage(dest, "tt")
    (dest / "latch.spice").write_text(launch.latch())
    (dest / "run.sp").write_text(deck(trial) if source is None else source)
    with (dest / "run.log").open("w") as log:
        subprocess.run(
            ["ngspice", "-n", "-b", "-r", "trace.raw", "run.sp"],
            env=dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1"),
            cwd=dest,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
    text = (dest / "run.log").read_text().lower()
    if "using klu" not in text or any(s in text for s in ("error", "warning", "aborted")):
        raise RuntimeError(f"check ngspice output in {dest}")
    return trace.read_raw(dest / "trace.raw", trial.stop())
