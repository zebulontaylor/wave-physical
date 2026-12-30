# Estimate wire RC before detailed routing

Use [pin placement](estimate.py) to compare cell moves. After global routing,
use the [guide estimator](guide.py) to find long detours before running the
detailed router. Both predict wire capacitance in fF per loaded net and
driver-to-sink resistance in Ω per receiving pin. The
[SPICE bridge](../estimated_wire/README.md) turns these values into π sections.
Use the [extracted network](../extracted/network.py) to check the finished route.

## Why the schematic underestimates the load

The [original schematic](../compact_rc/loads.py) assigns 1 fF to each
transmitter rail and most internal rails. It models timing branches with
fixed lengths and omits the wires to the boundary ports. On the
[2×2 tile](../compact_route/README.md#route-four-local-dots-together) this
adds up to 4.89 pF. OpenRCX reports 11.14 pF to ground plus 11.99 pF from
counting each inter-net capacitor on both incident nets. The resulting
23.13 pF is the summed load under grounded coupling. Explicit coupling in
SPICE depends on how the neighbouring nets switch. None of these totals
include transistor inputs, padding capacitors or the external 6 fF Q loads.

The means below cover all 2,946 loaded nets on `cut2_tx2`, in fF per net.
The final column gives the largest absolute error of the calibrated guide
estimate in each group.

| Network | Nets | Schematic | Placed | Guided | Extracted | Worst guided miss (estimate → extracted) |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Transmitter rails | 512 | 1.00 | 6.45 | 6.27 | 6.74 | `n208` 11.17 → 19.90 |
| Logic rails | 1,936 | 1.08 | 5.80 | 5.82 | 6.18 | `t650` 27.31 → 13.71 |
| Clock ladder | 108 | 1.00 | 2.80 | 2.58 | 2.38 | `b0_neg10` 3.39 → 2.03 |
| Pulse taps | 48 | 1.00 | 2.71 | 2.62 | 2.55 | `b2_1` 3.19 → 4.20 |
| Branches | 64 | 9.95 | 9.98 | 10.07 | 12.23 | `p2_0_b1` 17.61 → 27.54 |
| Leaves | 172 | 8.68 | 15.40 | 15.33 | 19.10 | `p0_2_l1` 26.69 → 41.87 |
| Held inputs | 64 | 0 | 30.66 | 34.34 | 44.42 | `d16` 56.67 → 94.03 |
| Stored outputs | 40 | 0 | 7.28 | 5.71 | 5.36 | `q8` 6.96 → 9.35 |
| Clock input | 1 | 0 | 76.34 | 65.17 | 56.85 | `clk` 65.17 → 56.85 |
| Clear | 1 | 0 | 192.82 | 183.97 | 148.03 | `clear` 183.97 → 148.03 |

## What the global guide reveals

[Four mirrored rails](../compact_repairs/README.md) each span 49.24 µm
and get the same placement estimate of 10.87 fF. Two of them, `n332` and
`n574`, take 25 grid steps. The other two take seven. The calibrated
guide estimate separates them into 26.13 and 9.94 fF groups. Extraction
gives 36.20, 31.64, 13.85 and 10.83 fF respectively. Even matching
guide lengths can lead to different coupling capacitances.

On `n574` the maximum resistance estimate rises from 25.56 Ω to 89.79 Ω
when the guide is available. Extraction gives 87.73 Ω. After the
[guide repair](../compact_repairs/README.md#choose-shorter-guides), the
new guide predicts 13.16 fF and 24.53 Ω. Extraction gives 11.93 fF and
14.26 Ω. The placement estimate stays unchanged.

The ten highest predicted data loads from placement missed all ten of
the highest extracted loads on the original tile. The guide identified
four. On the repaired tile the guide missed all ten. The detailed router
can change track assignments, pin access, vias and neighbours even on
unmodified nets. Each estimate represents an average load with grounded
coupling and cannot certify pulse survival.

## Error on held-out layouts

Each entry gives mean absolute error in fF per net / Ω per sink. The raw
models use the OpenROAD SKY130 HD platform coefficients. The calibrated
models use one independent fit to [`dot4_inset`](../compact_route/dot4_inset.json).
The other routes share substantial logic. The two TX2 trials use exactly
the same placement, so their errors are correlated.

| Layout | Nets / sinks | Schematic | Raw placement | Calibrated placement | Raw guide | Calibrated guide |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `dot4_tight` | 754 / 1,557 | 5.29 / 12.22 | 1.66 / 9.16 | 1.15 / 6.22 | 1.52 / 5.36 | 1.14 / 4.74 |
| `cut2_tx2` | 2,946 / 6,228 | 6.31 / 15.90 | 1.88 / 9.97 | 1.53 / 7.40 | 1.70 / 6.13 | 1.43 / 5.03 |
| `cut2_guide` | 2,946 / 6,228 | 6.28 / 15.92 | 1.85 / 9.94 | 1.48 / 7.39 | 1.69 / 6.18 | 1.40 / 5.12 |
| `cut2_short` | 2,926 / 6,084 | 8.65 / 21.10 | 2.10 / 12.42 | 1.85 / 9.67 | 1.62 / 6.28 | 1.40 / 5.43 |
| `dot4_auto` | 754 / 1,557 | 5.34 / 12.93 | 1.56 / 10.05 | 1.33 / 7.01 | 1.30 / 5.17 | 1.09 / 4.39 |

The [error distributions](results.json) include nearest-rank p95 errors,
histograms, group means, input hashes and largest misses by network.
Arrays follow the order in `models`. Histogram bins include their upper
edge and end with an overflow bin. Each `worst` entry gives the net or
sink name, prediction and extracted value. The reference is the
[SPEF reader's](../wires/report.py) total incident C and shortest
driver-to-pin path R. The [known reset extraction warning](../compact_route/README.md)
on the tight dot affects its clear network.

## Run a forecast

From `wave-physical`, use a [compact trial](../compact_route/README.md).
Placement requires only `placed.def` in nm, `cells.lef` and `graph.json`.
The guide pass also needs the global guide that the detailed router
will receive. Neither pass reads a detailed route, extraction or waveform.

```sh
trial=build/surfing/compact_route/cut2_tx2
python3 -B -m surfing.pre_rc "$trial" > /tmp/tx2-placed.json
python3 -B -m surfing.pre_rc "$trial" --guide route.guide > /tmp/tx2-guided.json
python3 -B -m surfing.pre_rc build/surfing/compact_route/cut2_guide --guide imported.guide > /tmp/tx2-repaired.json
```

Use `--raw` for platform values or `--model FILE` for a different
coefficient file of the same kind. The Python interface accepts the
same folder and either a path, coefficient dictionary or `None` for raw RC.

```python
from surfing.pre_rc import estimate, guide

folder = "build/surfing/compact_route/cut2_tx2"
for forecast in (estimate.predict(folder), guide.predict(folder)):
    print(forecast["rc"]["n574"]["cap_ff"], forecast["sink_r"]["xg613:cf"])
```

### How the estimates work

The [placement reader](../grouping/group.py) transforms the centre of
each pin's broadest LEF access patch by the instance orientation.
External ports use their DEF centres. One or two sinks use the exact
rectilinear tree length given by the bounding box half perimeter.
Larger nets use a Manhattan minimum spanning tree rooted at the driver.
Each edge contributes once to C. Each path contributes its own horizontal
and vertical distances to R. A path with horizontal travel includes a
single pair of via2 transitions.

For the raw placement model, `sky130hd.rc` gives 0.214962 fF/µm and
0.1567 Ω/µm horizontally on met3, 0.136233 fF/µm and 0.8929 Ω/µm
vertically on met2, and 3.368786 Ω per via2. The
[placement fit](inset.json) uses separate horizontal and vertical C
coefficients for D and Q, other nets with at most two sinks, and the
remaining trees. On a short internal wire it uses 0.225 and 0.218 fF/µm.
The stand-alone dot has no shared D trunks. Its fit transfers poorly to
those wires, where raw placement gives 4.86 fF mean absolute error
versus 15.81 fF calibrated on the TX2 tile.

The guide model counts unique preferred-direction grid edges and joins
overlapping adjacent layers. It maps each pin to the nearest guide cell,
breaking distance ties by layer, and rejects gaps above two grid steps.
It replaces the grid's pin span with the exact physical span on each
axis and retains extra steps for branches and detours. Grid pitch is
6.90 µm in these trials. Raw C uses met2 through met5 lengths. The
[guide fit](guide_inset.json) weights the three groups' pin spans
separately, then adds 0.089 fF/µm for the first two extra steps and
0.145 fF/µm thereafter. To estimate R it finds a path to each sink,
charging ten search units per planar step and one per layer change.
The first four R coefficients apply to corrected lengths on met2
through met5 and the last three to via2 through via4 counts.

### Reproduce calibration and validation

From `wave-physical`, the unit tests use synthetic placements and the
saved summary. Refitting needs NumPy and the extracted inset dot.
[Validation](validate.py) needs the five held-out builds in the table
and the calibration build. Run with `pipefail` to preserve errors.

```sh
python3 -B -m unittest discover -s surfing/pre_rc
set -o pipefail
fit=build/surfing/compact_route/dot4_inset
python3 -B surfing/pre_rc/calibrate.py "$fit"
python3 -B surfing/pre_rc/calibrate.py "$fit" --guide
python3 -B surfing/pre_rc/validate.py | cmp - surfing/pre_rc/results.json
```

The [fitter](calibrate.py) weights squared error inversely with wire or
path length. For the guide fit it adds a quadratic penalty toward the
platform values to stabilize rarely used layers. The two commands print
the placement and guide coefficients without replacing the saved fits.
The final command succeeds silently if all comparison results and
input hashes match.
