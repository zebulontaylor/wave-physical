# Add two unsigned two-bit words with a traveling pulse

The [adder](add2.py) accepts all 16 operand pairs back to back and returns
a three-bit result. At 550 ps per launch in the typical corner, each
result overlaps the **next** half-adder sum and carry by at least 113.6 ps.
That overlap uses the half-supply crossings of all five active rails.
The four operand bits use one active rail per bit and return to zero
between successive words, including repeated values.

## Follow a carry

The first stage adds the low bits and relays both high bits. The next
arithmetic stage computes the high-bit XOR and the majority of the two
high bits and incoming carry. The final XOR combines the propagated
carry with that first XOR. Matched buffers keep the low sum and high
carry aligned with the high sum. For example, packed input 7 has
`A = 3`, `B = 1`. The half adder sends a carry into the full adder,
producing `100`. Bits 1–0 encode A, bits 3–2 encode B.

The short [three-stage adder](traces/tt_add2.json) uses the same gates as
[the arithmetic graph](../../../wave-array/surfing/graph.py). Its 11
dual-rail cells and three timing taps use 356 transistors. The
[ten-stage variant](traces/tt_links.json) adds seven rows of four
`sbuf` cells between the half and full adders. Those 28 relays extend
the transport path for the overlap test. Including timing, the longer
circuit uses 1,154 transistors. Device counts exclude ideal sources and
lumped wire and load capacitances. The [tile area model](../area/README.md)
separately accounts for device widths and cell footprints.

One 50% duty-cycle root with 30 ps edges drives the
[timing path](../pulses/chain.py). Its tap loads are four
[dual-rail gates](../cells/dual.spice) per stage and three on the final
stage. Each internal data rail drives the next gate or pair of gates
and 1 fF of wire. The longer path uses 1.4 µm NMOS widths instead of
0.8 µm in the traveling inverter pairs to match the relay delays.
The timing taps are outputs of that circuit.

## Test pulse timing

For the phase experiments, piecewise-linear sources drive the input
rails with 30 ps edges. The table gives the launch delay from the root
to the data at half supply, the data pulse width and the periods for
the two circuits. All values are in ps. Settings are selected separately
at each corner. Output loads are 6 fF per rail.

| Process, supply and temperature | Delay | Width | Short period | Long period | Long result window after root | Minimum overlap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| TT, 1.8 V, 25 °C | 50 | 180 | 1000 | 550 | 757–828 | 113.60 |
| FF, 1.95 V, −40 °C | 35 | 120 | 700 | 360 | 474.5–513.5 | 81.93 |
| SS, 1.4 V, −40 °C | 130 | 500 | 3000 | 1600 | 2257–2515 | 257.67 |

Each gate must produce one full pulse on the expected rail of every
word. The checker counts all rises and falls, including during drain.
It checks the upstream event that can trigger each gate. The majority
gate can fire on the second agreeing input. Every pulse must reach
90% of supply. On the three result bits, the opposite rail must stay
below 30% while the active rail exceeds half supply. The result window
intersects the contiguous sampled intervals above 90% around all 48
result peaks. This is an observation window for these inputs, without
a setup or hold allowance. Output excursions extend beyond the supply
rails. For example, the ten-stage TT output spans −0.045 to 1.896 V.
The test uses ideal supplies and lumped loads. It cannot establish
safe voltage limits or account for coupling on a routed layout.

For a separate phase test, launch `3 + 1` four times. Advance the
second data pulse and delay the third by equal amounts while keeping
the root periodic. For each result bit, subtract one period from the
distance between the two rising edges and take the absolute value.
The table gives the largest residual across the three bits.

| Process | Input spread (ps) | Three stages (ps) | Ten stages (ps) | Ten stages, assist grounded (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT | 60 | 31.24 | 4.82 | 59.99 |
| FF | 40 | 20.68 | 3.91 | 40.03 |
| SS | 180 | 96.15 | 2.34 | 179.73 |

Grounding every `fast` input leaves the data devices, loading and
input schedule unchanged. All four words still decode correctly
from the pulse order, but none of the six unassisted trials has
one shared 90% observation window. At SS the 8 ps maximum timestep
exceeds the reported residual. The crossing estimates use linear
interpolation. Allowing one whole timestep per crossing raises the SS
ten-stage residual to at most 18.35 ps on the sampled traces. That
allowance covers interpolation, without bounding solver error.
The [predecessor test](../review/adder.py) matches the preceding
launch intervals. Both tests use one carry pattern.

### Shorten the interval

The ten-stage input-pulse test keeps the same data delay and width
while shortening the root period. These are discrete probes. They
do not establish a minimum period for a continuous stream.

| Process | Passing periods (ps) | Failed period (ps) | First failure |
| --- | --- | ---: | --- |
| TT | 550, 475, 420, 300 | 220 | Only one pulse at the first tap for 16 root edges |
| FF | 360, 315, 280, 200 | 160 | The second pulse at the final tap peaks at 1.524 V, below 1.755 V |
| SS | 1600, 1400, 1250, 900 | 600 | Only one pulse at the first tap for 16 root edges |

At the failing TT and SS points, the middle result bit produced only
12 and 6 pulses respectively. At FF all 16 words still decode at
half supply. Checking the tap voltage catches a failure that a
word comparison alone would miss.

## Check the stored results

The `*_ports` decks replace the ideal pulsed inputs with four
[transmitters](../io/io.spice). Static data changes one quarter
period before its root edge. A shortened first tap drives all four
transmitters, then ten taps drive the arithmetic and relay gates.
Each output rail drives a receiver input and 3 fF. Reset clears
the three receivers before the first launch. Each Q drives 6 fF.
This circuit uses 1,274 transistors including pulse generation.

The checker requires exactly the expected transitions on each Q
and samples all three stored bits two periods after each launch.
It requires a high above 90% or a low below 10% throughout a
±20 ps band. This is a timed observation of the receiver latches.
The deck has no additional sampling flop.

All 16 launches produced the expected stored result and all 22 Q
transitions arrived in order at each corner. The Q delay range
covers bits that changed. Times are in ps from the launch root.

| Trace | Period | Q change | Q sample | Minimum overlap |
| --- | ---: | ---: | ---: | ---: |
| [TT](traces/tt_ports.json) | 550 | 905.61–950.73 | 1100 | 115.64 |
| [FF](traces/ff_ports.json) | 360 | 564.89–592.36 | 720 | 80.12 |
| [SS](traces/ss_ports.json) | 1600 | 2738.07–2880.04 | 3200 | 313.29 |

## Reproduce

Run from `wave-physical` with Python 3.10 or newer. The first command
checks the [archive](results.json) and [crossings](traces/) offline.
The other two use ngspice and the [pinned SKY130 models](../README.md#reproduce).
The saved transients use ngspice 45.2 with KLU.

```sh
python3 -B -m unittest discover -s surfing/arithmetic
python3 -B surfing/arithmetic/add2.py --quick
python3 -B surfing/arithmetic/add2.py
```

The quick trial writes `build/surfing/arithmetic/quick.json` and
checks all 16 inputs at TT on the short circuit. The full sweep writes
`results.json` in the same build directory. The full results include
the unassisted controls and the shorter launch intervals, so inspect
the `passed` and `reason` fields for each trial. Use `--out DIRECTORY`
for isolated runs. In that case, JSON files go directly under the chosen
directory and decks, simulator logs and raw traces go under its
`build/surfing/arithmetic/`.

The simulator saves each monitored rail and tap from startup through
drain. Files in `traces/` keep all interpolated half-supply crossings
for the short, long and stored-result streams. The top-level per-trial
JSON files in the build contain the same measurements grouped by launch
for [timing replay](../../../wave-eda/surfing/compare.py).
The [shared model cards](../tile/shared.py) preserve the transistor
dimensions while avoiding per-device copies of the same BSIM parameters.
