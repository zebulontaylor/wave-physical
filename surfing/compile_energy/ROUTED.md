# Choose a routed arithmetic library

Use the same lowered graph, training words and clocks to compare
different cell libraries. The [selector](routed.py) remeasures each
ngspice trace against its own audited route. It requires an identical
logical netlist, device corner, Narrow control library and simulator
settings. Each profile supplies its own arithmetic LEF, extracted cells
and coupled SPEF.

## Run the comparison

Start in `wave-physical` with the [adder graph and example words](../compile/README.md#run-the-adder)
and the [routing environment](../compile_route/README.md).
The commands below route both libraries separately. If you already have
the two audited routes, set `route` to their parent directory and omit
the first two router commands. Use fresh training directories.

```sh
src=../wave-eda/build/surf_lower/add8_wave
route=build/surfing/compile_route
work=$(mktemp -d)
folded="$route/add8_wave_place"
weak="$route/add8_wave_weak_place"
python3 -B -m surfing.compile_route "$src.json" "$src.hex" "$folded" --optimize --seed 37
python3 -B -m surfing.compile_route "$src.json" "$src.hex" "$weak" --optimize --seed 37 --weak
nice -n 15 python3 -B -m surfing.compile "$src.json" "$src.hex" \
  --route "$folded" --out "$work/folded"
nice -n 15 python3 -B -m surfing.compile "$src.json" "$src.hex" \
  --weak --route "$weak" --out "$work/weak"
nice -n 15 python3 -B -m surfing.compile_energy.routed "$src.json" "$src.hex" \
  --candidate "$folded" "$work/folded" --candidate "$weak" "$work/weak" \
  --read 1653.75 --out "$work/comparison" --holdout surfing/compile_energy/evidence/routed/challenge.hex
```

Supply one `--candidate` per library. The direct inputs to the selector
are a route directory and its **training sweep**, including `trace.raw`.
Use `--read` on the selector alone to test a required read on every
candidate. Omit it to use each training sweep's own midpoint. The
[route objective](../compile_route/ranking.py) rejects electrical failures
and candidates more than one simulation step below the best time margin.
It then minimizes the largest relative penalty across wire loads, area
and energy per launch. Every burst must have the same stop time.

The selector writes `selection.json` before opening the optional holdout.
That file binds each result to the training deck, trace, cells, route
audit and SPEF. The full trace hash includes ngspice's run timestamp.
Use `samples_sha256` to compare sample payloads between repeated runs.
The winner alone runs against the disjoint holdout, without retuning.
Exit status 1 means no winner or a failed holdout. To check the archived
comparisons offline, run
`python3 -B -m unittest discover -s surfing/compile_energy`.

## Eight-bit adder at TT

Both layouts use 143 logic and relay gates, 16 transmitters, nine receivers
and one timing spine. The same placement algorithm and seed operated on
each library's actual cell widths and pin locations. Both routes connected
410 nets with zero OpenROAD routing violations. The [training decision](evidence/routed/selection.json)
retained both candidates after the 5 ps margin test and chose Weak.
The heaviest timing leaf grew from 25.15 to 36.37 fF even though total
wire capacitance fell from 1,101.59 to 1,046.76 fF.

| Measured quantity | [Folded](../compile_route/evidence/routes/add8_wave_place.json) | [Weak](../compile_route/evidence/routes/add8_wave_weak_place.json) |
| --- | ---: | ---: |
| Drawn cell area (µm²) | 5,512.79 | 5,169.96 |
| Row area (µm²) | 10,044.63 | 9,639.24 |
| Wire length (µm) | 8,350.86 | 7,868.87 |
| [Training](evidence/routed/add_train.json) supply energy (pJ/result) | 38.7740 | 24.1012 |
| [Six-word comparison](evidence/routed/add_test.json) supply energy (pJ/result) | 39.0670 | 24.4905 |
| [Three occupied periods](evidence/routed/add_intervals.json) (pJ/period) | 39.0794 | 24.5852 |
| Minimum Q margin before / after read (ps) | 241.25 / 188.75 | 251.25 / 208.75 |

The six-word comparison repeats the [Folded operands and read](../compile/evidence/routed_place/add8_wave_tt_holdout.json).
The same 720 ps launch period, 360 ps clock high time, +70 ps data offset
and 1,653.75 ±20 ps read apply throughout. Weak reduced integrated supply
energy per correct result by 37.31% on this burst. Both supply measurements
include startup and drain, and exclude ideal sources and external HD banks.

The [separate test](evidence/routed/challenge.hex) contains ten inputs
sampled without replacement using `random.Random(721657)` and three pairs
of operands that cross the 255 to 256 carry boundary. None of these words
appears in either six-word burst. The selected [Weak layout](evidence/routed/challenge.json)
passed 2,544 driver events and all 144 stored bits. The minimum margins
were 246.25 and 208.75 ps before and after the read. Total supply energy
was 384.976 pJ, or 24.061 pJ per result. The [last 13 complete launch periods](evidence/routed/challenge_intervals.json)
averaged 24.015 pJ. The comparison covers these finite TT bursts with
an ideal input clock and 5 ps maximum integration step.

For a graph with three-input XORs, run
`python3 -B -m surfing.boost_power.loads "$weak"` to flag pairs exceeding
the [20 fF wire limit](../boost_power/README.md). A stronger driver
has different geometry and needs a fresh placement and extraction.

## Check a shorter clock pulse on the same route

At 720 ps per word, shorten the high phase to 265 ps. Both the
[training](evidence/routed/short_train.json) and [six comparison words](evidence/routed/short_test.json)
still passed with a fixed 1,653.75 ps read. Energy on the comparison
fell from 24.491 to 24.237 pJ per result, a further 1.03%. The Q margins
stayed at 251.25 and 208.75 ps. This experiment uses the original six
comparison words. The separate 16-word test above used only 360 ps high.

The [threshold split](../compile_ocv/README.md#device-variation)
adds opposite 25 mV shifts to timing and data devices, then reverses
them. The [360 ps](evidence/routed/add_stress.json) and
[265 ps](evidence/routed/short_stress.json) runs use matching parameter
readbacks across all 2,103 devices. Peak is the lowest timing pulse
peak. Reset is the highest logic-input reset voltage.

| High (ps) | Positive shift | Peak (V) | Reset (mV) | Q margins (ps) | Occupied pJ/period |
| ---: | --- | ---: | ---: | ---: | ---: |
| 360 | Data | 1.78575 | 7.64 | 261.25 / 233.75 | 23.048 |
| 265 | Data | 1.72645 | 7.48 | 261.25 / 233.75 | 22.782 |
| 360 | Timing | 1.77192 | 237.93 | 246.25 / 183.75 | Rejected |
| 265 | Timing | 1.70394 | 5.96 | 241.25 / 183.75 | 26.224 |

At 360 ps high with the positive timing shift, pair 144 and its input
at gate 151 missed the required simultaneous reset below 180 mV despite
54 correct stored bits. At 265 ps high the shortest simultaneous reset
was 55 ps. The narrower pulse passed both deterministic stresses, with
less margin above the 1.62 V timing-peak limit. These two cases do not
establish variation tolerance across other devices, corners or words.

To reproduce from the same `src`, `weak` and `work` directories, run

```sh
nice -n 15 python3 -B -m surfing.compile "$src.json" "${src}_holdout.hex" \
  --weak --route "$weak" --high-ps 265 --read 1653.75 --out "$work/short"
nice -n 15 python3 -B -m surfing.compile_ocv "$src.json" --route "$weak" \
  --frozen "$work/short/results.json" --seeds --split-mv 25 --out "$work/short_stress"
nice -n 15 python3 -B -m surfing.compile_ocv "$src.json" --route "$weak" \
  --frozen surfing/compile_energy/evidence/routed/add_test.json --seeds --split-mv 25 \
  --out "$work/default_stress"
```

The final command exits 1 after writing the rejected timing case in
`summary.json`. Full mask checks for this placement are in the
[assembly report](../assembly/compiled/add8_wave_weak_place.json).
