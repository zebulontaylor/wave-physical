"""Summarize the sampled fork delays and plot the TT phase response."""

import csv
from dataclasses import asdict
import json

import matplotlib.pyplot as plt
import numpy as np

from sweep import BUILD, CELLS, CORNERS, HERE, LOAD_FF, SLEW_PS, hd, save


def summarize(rows):
    for name, corner in CORNERS.items():
        for cell in CELLS:
            cases = [r for r in rows if r["corner"] == name and r["cell"] == cell]
            if not cases:
                continue
            phases = [r for r in cases if r["kind"] == "phase"]
            pulses = [r for r in cases if r["kind"] == "pulse"]
            bad = [r for r in cases if r["kind"] != "pulse" and r["status"] != "ok"]
            result = dict(corner=name, cell=cell, early_ps="", late_ps="", span_ps="",
                          worst_slew_ps="", input_ff="", bad_steps=len(bad), after_root="",
                          lost_pulses=sum(r["status"] == "lost" for r in pulses),
                          runt_pulses=sum(r["status"] == "runt" for r in pulses),
                          other_failures=sum(r["status"] not in ("ok", "lost", "runt")
                                             for r in pulses), pulses=len(pulses))
            if not bad:
                # Use each polarity's own STA interval. The phase sweep also
                # includes out-of-range points to compare the two responses.
                er, ef, lr, lf = corner.arrivals
                bounds = {"rise": (er, lr), "fall": (ef, lf)}
                valid = [r for r in phases if bounds[r["edge"]][0] <= float(r["input_ps"])
                         <= bounds[r["edge"]][1]]
                times = [float(r["output_ps"]) for r in valid]
                result.update(early_ps=min(times), late_ps=max(times),
                              span_ps=round(max(times)-min(times), 3),
                              worst_slew_ps=max(float(r["slew_ps"]) for r in valid),
                              input_ff=round(np.mean([float(r["input_ff"]) for r in valid]), 3),
                              after_root=sum(float(r["settle_ps"]) > corner.period for r in valid))
            yield result


def plot(rows, dest):
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.5), sharex=True, sharey=True)
    colors = {"fixed": "#555c66", "rc10": "#b65828", "dlxtn_1": "#007c75",
              "boost4c20": "#2c66bb", "boost4c32": "#8739a0"}
    for axis, edge in zip(axes, ("rise", "fall")):
        axis.axvline(1600, color="#7a8086", ls=":", lw=1)
        axis.set_title(f"Input {edge}")
        axis.set_xlabel("Input crossing (ps)")
        axis.grid(alpha=.2)
        for cell, color in colors.items():
            points = [r for r in rows if r["corner"] == "tt" and r["cell"] == cell
                      and r["kind"] == "phase" and r["edge"] == edge and r["status"] == "ok"]
            axis.plot([float(p["input_ps"]) for p in points],
                      [float(p["output_ps"]) for p in points], color=color, marker="o",
                      markersize=3, label=cell)
    axes[0].set_ylabel("Output crossing (ps)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=len(labels), frameon=False)
    fig.suptitle("Carry-save fork at TT, 9.514 fF load")
    fig.tight_layout(rect=(0, .09, 1, .96))
    fig.savefig(dest, dpi=150)
    plt.close(fig)


def main():
    with (BUILD / "arrivals.csv").open() as f:
        rows = list(csv.DictReader(f))
    save(BUILD / "summary.csv", list(summarize(rows)))
    plot(rows, BUILD / "arrival.png")
    manifest = {
        "load_ff": LOAD_FF, "slew_ps": SLEW_PS,
        "assist_sha256": hd.digest(HERE / "assist.spice"),
        "cells": {name: asdict(cell) for name, cell in CELLS.items()},
        "corners": {},
    }
    for name in (*CORNERS, "ss_pulses"):
        corner = CORNERS[name.split("_")[0]]
        folder = BUILD / name
        log = (folder / "run.log").read_text().splitlines()
        # Normalize the checkout path so the deck hash travels with the results.
        deck = (folder / "run.sp").read_text().replace(str(HERE), ".")
        manifest["corners"][name] = {
            **asdict(corner), "simulator": log[-1].split()[0],
            "deck_sha256": hd.sha256(deck.encode()).hexdigest(),
            "models_sha256": hd.digest(folder / "models.spice"),
            "hd_sha256": hd.digest(folder / "hd.spice"),
        }
    (BUILD / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
