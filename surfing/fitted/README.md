# Predict timing under live gate loads

Use the [TT](tt.json), [FF](ff.json) or [SS](ss.json) table in
[pulse replay](../../../wave-eda/surfing/) to estimate when the active
rail crosses half supply and how long it stays high. Each row identifies
the gate, input pattern in pin order and number of loads. The tables use
the [isolated cells](../cells/) and the same process, supply and temperature.
They replace the delay and width curves and keep the isolated input width,
overlap and recovery checks.

## Connected measurements

Each [ngspice circuit](measure.py) places the gate between live dual-rail
buffers. An input driver feeds the tested gate and, for `sand` and `smaj`,
a second buffer. Each output drives one or two buffers. Every connection
adds 1 fF per rail. The final buffers drive 6 fF per rail. Independent
piecewise-linear sources excite the drivers and timing inputs. Their
pulse widths and ramp durations come from the
[cell characterization](../cells/characterize.py).

For each pattern, one launch holds all assist inputs low and 18 launches
move the central assist pulse relative to the data. The phase coordinate
uses measured crossings at the gate. It is the last enabling rise minus
the assist rise. A majority gate uses the first two agreeing inputs.
Interpolate linearly between adjacent points and use the unassisted delay
and width outside the measured phase range.

In separate launches, one enabling pin at a time gets a 20, 50 or 100 ps
head start at its **driver input** at TT. FF and SS scale these shifts
by the nominal data width relative to 180 ps. The head start changes in
the driver. The [fit](fit.py) uses the measured separation at the tested
gate. At each pin it fits a line through zero to the difference from the
phase curve, using only the first two shifts. For an early pin `i`, let
`s` be the smaller of its head start and `skew_limit_ps`. Add
`s * delay_per_ps[i]` and `s * width_per_ps[i]` to the interpolated values
before applying any delay scale. The limit is 40 ps at TT, 27 ps at FF
and 118 ps at SS. It bounds extrapolation. It does not define how much
skew a gate can tolerate.

## Validation circuits

The [validation](validation.json) holds out the 100 ps shift and all
four connected arithmetic circuits. The gate fit uses no dot product
or tile measurements. Each validation circuit runs 16 consecutive words
per corner on a [transistor timing chain](../pulses/chain.py).

* `add2` and `links` use the [two-bit adder](../arithmetic/add2.py)
  with zero and seven inserted buffer levels respectively. Data comes
  from 30 ps ramps. Each output drives 6 fF.
* `mul2` uses the [two-bit multiplier](../../../wave-array/surfing/graph.py).
  `carry` chains three full adders for two three-bit operands and a
  carry-in. Both use [launch converters and receivers](../io/io.spice)
  with 3 fF per receiver input and 6 fF on its stored output. The check
  measures the pulses at the receiver inputs.

The two-bit circuits cover every input word. The three-bit adder uses
[16 directed words](verify.py) out of 128. The checker counts pulses on
both rails through drain and verifies each internal logic value and
packed result. It measures the last enabling input's 20–80% rise time,
half-supply width, phase, skew and assist waveform.

The local delay and width errors use the actual SPICE inputs at each
gate. The output errors propagate predictions from the first data
inputs using measured timing taps. All signed errors are prediction
minus measurement in ps. `mae_ps` is the mean absolute error and
`p95_ps` is the nearest-rank 95th percentile of absolute error.

Each entry below gives mean absolute output rise error in ps for the
isolated and connected tables respectively.

| Circuit | TT | FF | SS |
| --- | ---: | ---: | ---: |
| `add2` | 11.33 / 3.46 | 7.84 / 3.71 | 48.32 / 15.00 |
| `links` | 12.50 / 7.57 | 9.76 / 6.26 | 54.48 / 8.41 |
| `mul2` | 10.95 / 2.15 | 8.58 / 1.72 | 33.80 / 21.73 |
| `carry` | 12.17 / 3.27 | 9.93 / 2.57 | 40.76 / 12.99 |

In 68 held-out skew tests per corner, the connected phase curve alone
gave mean absolute delay errors of 3.02, 1.94 and 14.50 ps at TT, FF
and SS. The pin correction reduced those to 0.48, 0.26 and 3.41 ps.
It increased mean absolute width error at SS from 14.04 to 14.78 ps.

The `waveform_quartiles` rows group transitions by measured waveform.
Each pair compares the bottom and top quarters, including ties at
the cutoffs. Skew excludes single-input buffers. These groups mix
different gates and loads. They show where the errors occur without
isolating the effect of changing one input.

At TT, local delay errors averaged 1.49 ps with one live load and
0.99 ps with two at interior gates. The first stage averaged 7.85 ps
and the terminal stage 5.18 ps. The fit uses the same one-load row
for a final receiver and a buffer. It also omits input slew, input
width, assist width and history as lookup dimensions. For example,
the local width error reached 30.76 ps in the three-bit adder. A
small average output error cannot certify a narrow pulse margin.

## Stress the final XOR

The [overlap test](limit.py) connects the XOR and buffer of a full
adder to its last XOR, then to a receiver. A two-tap spine drives
both logic levels. The first XOR toggles between one and zero and
the buffer pulses its false rail. With the data 50 or 100 ps after the
clock at TT, advance either branch by 0 ps and then by 70 to 180 ps
in 10 ps steps. The same data-width ratio scales these times at FF
and SS.

The [limits](limits.json) use the measured common high time of the
two inputs to the last XOR. The overlap check compares that time with
the isolated `min_overlap_ps`. A valid pulse crosses half supply twice
on the expected rail alone and reaches 90% of supply. The receiver
check samples its stored output at the end of each launch slot.
The narrowest valid and widest invalid samples are observations
for these particular waveforms.

Across 104 launches per corner, every invalid pulse failed the
overlap check. The check also rejected 12 valid pulses at TT, 10 at FF
and 24 at SS. With a 100 ps launch offset at TT, 40.06 ps of overlap
with the XOR early produced a peak of 56% of supply and a wrong stored
bit. With the buffer early, 40.10 ps gave a valid pulse. Both fall
below the 54 ps guard.

## Diagnose a missing dot-product bit

The [FF dot product](../tile/README.md#fast-corner-counterexample)
lost output pulses on launches 1 and 3. With the actual transmitter
and assist crossings at every gate, the connected tables predict
67.89 and 36.17 ps of overlap at `Xg474`. The circuit gave 35.27
and 19.11 ps. Timing delivery alone does not account for the error.

On launch 1 the XOR on input 464 fell first. Its predicted rise was
19.97 ps early and its pulse was 5.89 ps too wide. The other input,
buffer 466, rose 46.70 ps earlier in replay than in SPICE. That leaves
32.62 ps too much predicted overlap. A majority gate driving that
buffer, `Xg453`, saw three ones. Its third input arrived 35.865 ps after
the first two. Even with measured inputs, the aligned majority curve
predicted an output 18.87 ps early.

The [experimental correction](refine.py) uses a [separate sweep](extension.py)
of 80 launches per corner. Its parameters come only from these gate
measurements. The four small circuits, original dot product and six-word
`v1b` dot product supply comparison traces. The [results](extension.json)
do not change the connected tables used by replay.

* For a unanimous majority, interpolate from the unanimous delay toward
  the delay with only the earliest pair agreeing. The interpolation
  saturates when the third input lags by a fitted fraction of the
  pair delay. The sweep delays the third one by 0–80 ps at TT.
* For an XOR or buffer, add the measured delay penalty for a second
  load on the input driver, averaged across inputs driven by logic.
  Transmitter inputs receive no penalty.
* Vary driver input width from 70% to 120% of nominal. Use separate
  slopes above and below nominal for the output width correction,
  clipping the change to the measured input-width range.

The extended model predicts 41.35 and 26.40 ps at the failing XOR.
The first value still exceeds the 36 ps guard. On the six-word TT
`v1b` comparison it reduced mean absolute output rise error from
19.72 to 10.57 ps but increased width error from 1.57 to 2.33 ps.
At SS it increased output rise error on all four small circuits.
Use these results to diagnose errors. The FF endpoint statistics omit
all four launches at the failed pin and cover the other 36 output events.

## Reproduce

From `wave-physical`, run the offline checks with Python 3.10+ and
the sibling `wave-array` checkout.

```sh
python3 -B -m unittest discover -s surfing/fitted
```

To regenerate the tables and error report, install ngspice and use
the [pinned SKY130 models](../README.md#reproduce). The scripts write
decks, diagnostics and measurements under `build/surfing/fitted/` and
remove raw vectors after reading them. The final comparisons check the
regenerated files against the saved results.

```sh
set -e
for c in tt ff ss
do
    python3 -B surfing/fitted/measure.py "$c"
    python3 -B surfing/fitted/fit.py "$c"
    python3 -B surfing/fitted/verify.py "$c"
    python3 -B surfing/fitted/limit.py "$c"
    cmp "surfing/fitted/$c.json" "build/surfing/fitted/$c.json"
done
python3 -B surfing/fitted/verify.py report
python3 -B surfing/fitted/limit.py report
cmp surfing/fitted/validation.json build/surfing/fitted/validation.json
cmp surfing/fitted/limits.json build/surfing/fitted/limits.json
```

For the experimental correction, run `python3 -B surfing/fitted/extension.py`
and then `python3 -B surfing/fitted/refine.py`. This writes the small
circuit comparison to `build/surfing/fitted/extension.json`. To include
the dot products, keep the matching [raw traces](../tile/README.md#reproduce)
in `build/surfing/tile/{dot4,dot4_ff,dot4_ss,v1b/dot4}/trace.raw` and run
`python3 -B surfing/fitted/refine.py --raw`. The reader checks each
sample hash against the corresponding archived trace.
