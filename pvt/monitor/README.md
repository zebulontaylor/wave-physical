# Measure four capture indices on a 10 ns reference

The [short monitor](short.v) launches a single transition and samples four
points along one chain. Tap 0 is nearest. The [controller](../../../wave-array/calibration/pvt/README.md)
checks ten reference captures on each of two rising and two falling probes.
Each tap must first change at the same index on all four probes. For
example, `3345` means taps 0 and 1 change at capture 3, tap 2 at capture 4
and tap 3 at capture 5. The [preset generator](../../../wave-eda/calibration/pvt/README.md)
requires a common guarded period for every supported library with that
reading.

The short monitor places taps after 13, 16, 18 and 23 delay cells.
The [longer control](pvt_sensor_wave.v) has 24 delay cells.
[Mixed4](mixed.v) taps the chain after 42, 44, 48 and 50 delay cells.
[Mixed4r](mixed_r3.v) uses 34, 36, 40 and 46. These counts exclude the
paired inverters that preserve polarity and put both rising and falling
arcs on the data path. Each source defines `pvt_sensor_wave`. Use one at
a time. Each layout has its own route and extraction, including tap
loads and propagated clock skew.

## Compare the routes

The table covers the 14 [characterized points](../lib/README.md) at
1.40–1.95 V. Area includes the clock tree after routing and excludes
fillers, control logic and wiring between blocks.

| Route | Mapped / routed area (µm²) | Distinct readings | Minimum aperture slack | Maximum symmetric arrival shift |
| --- | ---: | ---: | ---: | ---: |
| [Short](bounds.json) | 380.36 / 410 | 9 | 86 ps | ±0.2148% |
| [Long](tap4.json) | 385.37 / 415 | 8 | 145 ps | ±1.0955% |
| [Mixed4](mixed4.json) | 620.60 / 651 | 10 | 141 ps | ±1.0091% |
| [Mixed4r](mixed4r.json) | 673.15 / 703 | 11 | 122 ps | ±0.6265% |

At SS, 100 °C, 1.40 V and SS, −40 °C, 1.44 V the long route gives
`3345` twice. The compact tile can share one period there. The
[binary dot product](../datapath/binary_dot.json) needs different periods.
Replacing three `dlygate4sd3_1` cells in the last segment with one
`dlymetal6s6s_1` and one `dlymetal6s4s_1` gives `3344` and `3345`
respectively. This costs arrival margin. An additional ±1% shift leaves
−314.22 ps at tap 3 on the second point. The long route retains at least
19.27 ps at all 14 points under that stress.

The short route reports `1122` at both FF, −40 °C, 1.65 V and TT,
25 °C, 1.80 V. Mixing gate and metal delays before the first tap
separates them. On Mixed4r both transitions reach tap 0 in 8.948–8.970 ns
at FF and 10.330–10.350 ns at TT, giving `1222` and `2222`.

At SS, 1.60 V the two temperatures still share `3333` on Mixed4.
The six metal delays in the last segment of Mixed4r put tap 3 on
opposite sides of the third capture. At 100 °C it sees the new value
at capture 3. At −40 °C it retains the old value with 189 ps of hold
slack, then changes at capture 4. This gives `3334` at −40 °C.
An additional ±1% sensor shift would leave −112.63 ps there.

The [Mixed4r presets](../../../wave-eda/calibration/pvt/MIXED.md)
assign periods separately per layout. The 11 readings cover both
tiles with [±5% datapath delay variation and 20 ps extra skew](../../../wave-eda/variation/pvt/README.md)
and the binary dot product with nominal delays. The sensor shift
limits in the table apply independently. All four layouts give
distinct readings at the two lower-voltage SS controls, 1.28 and
1.35 V, which have no preset. These measurements do not establish
coverage between library points or bound actual local mismatch.

## Recompute the limits

For a rising or falling transition, let `E` and `L` be the early and
late arrival at the tap D pin relative to the local launch-cycle clock.
The [checker](check.py) requires both slacks below to be nonnegative
at the first capture index `k`. All times are in ps.

```text
hold slack  = E − hold − 20 − (k − 1) × 10015
setup slack = k × 9985 − L − setup − 20
```

The previous capture must retain the old value through the longest
reference periods. The new value must arrive before the shortest periods
expire. The 20 ps uncertainty is charged once per check. Signed hold and
setup limits come from the matching data transition. The independent
clock-width check allows a minimum half-period of 4990 ps. A 13-cycle
probe leaves one edge to launch and two to register and inspect the last
sample. A crossing beyond capture 10, a missed aperture, a polarity
disagreement or reversed tap order prevents publishing the gate manifest.

`max_shift_ppm` bounds a fractional reduction of each early arrival and
the same fractional increase of each late arrival. The reference guards
and library requirements stay fixed. `margin_1pct_fs` gives the least
signed slack under a ±1% shift. The loaded I/O check uses a 100 ps input
transition and 3 fF per output. It covers the falling-edge bench drive.
Gate export uses the unloaded tap outputs and stops SDF annotation at
each sampled Q.

Run the offline checks from `wave-physical` with Python 3.10+.

```sh
python3 -B pvt/monitor/check.py
python3 -B pvt/monitor/check.py pvt/monitor/tap4.json
python3 -B pvt/monitor/check.py pvt/monitor/mixed4.json
python3 -B pvt/monitor/check.py pvt/monitor/mixed4r.json
python3 -B -m unittest discover -s pvt/monitor
```

Each checker prints 16 lines with the first capture indices, nominal
guarded slack and ±1% slack. For new routes, configure the
[routing tools](../../route/README.md), [fetch the libraries](../lib/README.md)
and use fresh trial names.

```sh
python3 -B pvt/monitor/route.py short_example --short
python3 -B pvt/monitor/measure.py short_example
python3 -B pvt/monitor/route.py long_example
python3 -B pvt/monitor/measure.py long_example
python3 -B pvt/monitor/route.py mixed_example --mixed
python3 -B pvt/monitor/measure.py mixed_example
python3 -B pvt/monitor/route.py mixed_r3_example --mixed-r3
python3 -B pvt/monitor/measure.py mixed_r3_example
```

Inspect `build/pvt/monitor/short_example/bounds.json` and its sibling
`gate/` directory. Open `route/pvt_sensor_wave/<library>/paths.tsv`
for endpoint timing and `io.tsv` for the separate interface budgets.
Regenerate the preset table for the measured route before running
[closed-loop simulation](../closedloop/README.md).
