# A one-level dual-rail full adder

[The parity matrix with keepers](keeper.spice) drives the sum while
[`smaj`](../cells/dual.spice) drives the carry. Both cells receive the same
three dual-rail input pairs and the same timing pulse. Pack A into bit 0,
B into bit 1 and C into bit 2. A valid word selects one of `at` and `af`,
one of `bt` and `bf`, and one of `ct` and `cf`. Each selected rail pulses
high, then returns to zero.

Each of the first two input pairs either crosses or preserves the two
discharge paths. C grounds one path. Odd parity discharges `gt` and
raises `yt`. Even parity discharges `gf` and raises `yf`. The two extra
PMOS devices in the keeper version use the falling drain voltage on
the selected path to recharge the other drain.

## Why input history matters

In the [original matrix](parity.spice), the shared nodes `u0`, `u1`,
`v0` and `v1` can retain charge between launches. Consider a transition
from 7 to 3. A and B pulse on their true rails in both words, while C
changes from true to false. The discharged nodes on the previous path
can take charge from the drain that now needs to stay high. The output
inverter can then raise the wrong rail.

At TT with a 7 fF load, the [transition test](aperture.py) launches
65 words covering every ordered input pair once. Data arrives 36 ps
before the timing pulse. In the original matrix, all 16 transitions
that change C and keep B fixed produced a false pulse. On launch index
9, the 7 to 3 transition raised `yt` above 0.9 V from 194.849 to
345.731 ps after input arrival, peaking at 1.11962 V. The same cell
passed a [ten-word connected test](results.json) that omitted these
transitions. A [phase sweep](lut.py) repeats a word while measuring its
delay. It cannot predict this failure.

The original [schematic](aperture_parity.json) and
[extracted layout](aperture_layout.json) fail different subsets of
the transitions. With both keepers, the [schematic](aperture_keeper.json)
passes all 65 launches at each of three corners, including both threshold
shifts. The [extracted parity cell](aperture_keeper_layout.json) passes
all 65 launches per corner at nominal threshold. Its largest wrong-rail
peak is 30.57% of supply. Input skew can still suppress a correct pulse.
In the [connected dot product](../optimized/README.md), the original
parity network stored 115 instead of 123 on the third launch. With
the keepers, the same six-word schematic burst passed at TT.

## Measure phase and recovery

[The connected bench](run.py) uses one `sbuf` on each input and two
`sbuf` loads on each output. Each link has 1 fF of wire capacitance, and
each last-stage buffer drives 6 fF. A [local timing spine](../pulses/chain.py)
uses 0.8 µm NMOS inverters and drives one tap per level. The tap spacing
depends on its loads and position. The bench measures sum and carry
latency from the last input crossing at half supply. It checks the
sequence, polarity and peak of every pulse, including the four load
buffers. Recovery starts at the output rise. It ends when both outputs
stay below 10% of supply and both dynamic drains and reset gates stay
above 90% until the next input or timing pulse.

The [connected keeper adder](pairs.json) passes all 65 launches per
corner. At TT, the [two-level control](reference_tt.json) passes the
same 65 launches. The maximum sum delay falls by 36.3% on these
schematic circuits. The FF and SS reference sums use the
[shorter ten-word test](results.json) at the same periods and loads.
The carry column measures the one-level adder's majority cell.

| Corner | Period (ps) | Two-level sum (ps) | One-level sum (ps) | Carry (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT | 1000 | 147.21–152.61 | 86.18–97.17 | 61.35–87.58 |
| FF | 700 | 91.63–95.25 | 52.78–59.09 | 37.78–53.74 |
| SS | 3000 | 455.36–473.26 | 266.77–306.04 | 211.75–274.45 |

The [extracted bench](pairs_extracted.json) repeats all 65 launches
with the extracted timing spine, buffers, sum and carry cells. It
passes each corner. It includes capacitance inside each cell and
keeps the same 1 fF assumption for links between cells.

| Corner | First tap spacing (ps) | Sum (ps) | Carry (ps) | Sum recovery (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT | 100.36–101.38 | 115.53–131.19 | 79.23–109.38 | 411.83 |
| FF | 65.33–65.94 | 70.36–80.02 | 49.15–67.53 | 260.41 |
| SS | 297.38–300.93 | 368.49–417.93 | 275.49–352.43 | 1330.33 |

At each corner even the shortest sum delay exceeds the first tap
spacing. The input buffers deliver early data in this bench. Longer
paths can exhaust that lead.

The isolated tests use a 7 fF capacitor per output and trapezoidal
sources. Phase is data arrival minus timing-pulse arrival. In the
history test, the data leads by 20% of its pulse width. The local
variation test shifts the threshold of all ten evaluation NMOS devices
together by −25 or +25 mV. Neither the input sources nor the timing
pulse change. These are sensitivity tests without an assigned
probability. The isolated recovery times start at the input rise.

For skew, advance one input at a time while leaving the other two
aligned. For noise, pulse one inactive input rail together with the active
rails of word 0 or 7. These sweeps report which sampled cases pass,
including the first failure at each setting. They do not characterize
all combinations of input skew and noise.

| Corner | Period (ps) | Input width (ps) | Extracted parity delay (ps) | Latest recovery (ps) | One input half a width early |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 1000 | 180 | 96.60–108.12 | 494 | 23/24 |
| FF, 1.95 V, −40 °C | 700 | 120 | 59.51–67.18 | 312 | 24/24 |
| SS, 1.40 V, −40 °C | 3000 | 530 | 309.67–327.65 | 1583 | 16/24 |

Delay and recovery use the 65 aligned launches. The last column tests
eight words for each choice of early input. At each corner the six
inactive-input tests at 45% of supply pass with the extracted keepers.

## Replay the limiting pulse shapes

[The timing model](../../../wave-eda/surfing/native/README.md#interpret-the-fused-parity-trials)
combines [fitted curves](../fitted/) for the two-input gates, buffers
and majority cells with [isolated keeper curves](keeper/) at 6 and 11 fF.
The [history test at
11 fF](overlap.json) repeats the minimum overlap from the phase sweep
after changing C and keeping B fixed. With one input early, only
32 of 48 FF cases pass at 48 ps overlap. With 60 ps, all 48 pass.
The corresponding limits at TT and SS pass these sampled histories.

Two graph sizes and two input streams give four limiting launches
per corner in the timing model. For each launch,
[skew.py](skew.py) drives the isolated parity cell with the
three projected data pulses and the local timing pulse. It also drives
the preceding launch when one exists. Each trial uses linear data
ramps of 80 ps at TT, 55 ps at FF and 250 ps at SS. The timing-pulse
ramp uses the measured 20–80% duration divided by 0.6. The table
counts the limiting launches that pass at those slopes with the
extracted parity cell. A passing pulse crosses half supply once in
each direction, reaches 90%, keeps the other rail below half supply
and recovers within its slot.

| Timing schedule | TT, 800 ps | FF, 550 ps | SS, 2300 ps |
| --- | ---: | ---: | ---: |
| [0.95 µm, earlier transmitter data](witness.json) | 2/4 | 0/4 | 0/4 |
| [1.15 µm, period-matched transmitter data](witness115.json) | 4/4 | 4/4 | 0/4 |

At TT the 0.95 µm dot product has a 7 to 3 transition at node 312.
The input overlap of 74.926 ps exceeds the 72 ps table limit, yet
the expected output peaks at only 0.776 V. The FF tile has a similar
failure at node 1245 with a peak of 0.821 V. On the 1.15 µm schedule
all four SS launches miss half supply. Increasing the FF ramp duration
by 25% causes both 1.15 µm dot-product pulses to peak below the 1.755 V
requirement. These tests isolate local pulse-shape errors. They use
projected upstream arrivals and omit the rest of the connected tile.

As a sensitivity test, hold the projected rises fixed and lengthen only
the data pulses from `sbuf` by 32% at TT, 24% at FF and 51% at SS.
All 12 limiting launches then pass on each schedule.

## Drive the adder with transistors

[The five-cell test](drivers.py) moves the ideal sources back one
level. It uses a pulse-model replay to recover each driver's input
values, arrival times, widths and local timing pulse. Each of the
three drivers feeds both the sum and carry through a 1 fF link.
The sum and carry outputs see 6 or 11 fF according to fanout.
Every `sxor3` uses the extracted keeper layout. The majority cells
and buffers use transistor schematics.

For the second run, substitute [`wsbuf`](../cells/width/width.spice)
for each `sbuf` among the three drivers. The PMOS in the third reset
inverter shrinks from 1.10 to 0.42 µm. The fourth inverter's NMOS and
PMOS grow from 0.55 and 1.10 µm to 1.25 and 2.50 µm. This delays the
falling edge of the buffer output. The [results](drivers.json)
check all five cells on the limiting launch and its predecessor
when present.

| Timing schedule | Buffer | TT | FF | SS |
| --- | --- | ---: | ---: | ---: |
| 0.95 µm | `sbuf` | 3/4 | 1/4 | 2/4 |
| 0.95 µm | `wsbuf` | 4/4 | 4/4 | 4/4 |
| 1.15 µm | `sbuf` | 3/4 | 4/4 | 0/4 |
| 1.15 µm | `wsbuf` | 4/4 | 4/4 | 4/4 |

The 1.15 µm tile's first launch in the 324-word stream exposes a
TT failure at node 991. With real drivers, the inputs overlap for
90.9 ps but the sum peaks at 1.495 V, below the 1.62 V requirement.
At SS, node 1245 on launch 72 misses even the half-supply crossing.
The modified buffers widen the common high interval and restore
both pulses. The surrounding timing network, other launches and
receiver remain outside this test.

![Measured input and sum voltages for the TT and SS tile cases](waveforms.svg)

## Area per full adder

The [drawn dimensions](../layout/README.md) include both rails.
They exclude routing between cells, timing distribution and I/O.
The original graph can use the carry one level before the sum. The
connected test adds a carry buffer to deliver both at the same level.

| Implementation | Arithmetic cells | Transistors | Drawn area (µm²) |
| --- | --- | ---: | ---: |
| Two levels | 2 `sxor`, 1 `sbuf`, 1 `smaj` | 120 | 360.35 |
| Two levels, aligned carry | 2 `sxor`, 2 `sbuf`, 1 `smaj` | 146 | 440.42 |
| One level | [`sxor3` with keepers](../layout/keeper.spice), 1 `smaj` | 68 | 195.19 |

The extra keepers fit in the 17.48 × 5.44 µm parity cell. The sum and
carry together take 45.8% less cell area than the original four cells.
The [device count](run.py) reports the HD folding estimate separately
for comparison with the [area model](../area/estimate.py).

## Reproduce

Run from `wave-physical` with Python 3.10+ and ngspice. The scripts
use the [pinned SKY130 models](../README.md#reproduce) and write decks,
logs and measurements under `build/surfing/fused/`. Each simulation uses
one ngspice thread.

```sh
python3 -B surfing/fused/run.py --quick
python3 -B surfing/fused/run.py --mode v1 --corner tt
mv build/surfing/fused/pairs.json build/surfing/fused/reference_tt.json
python3 -B surfing/fused/run.py
python3 -B surfing/fused/run.py --extracted
python3 -B surfing/fused/aperture.py --cell parity
python3 -B surfing/fused/aperture.py --cell layout
python3 -B surfing/fused/aperture.py --cell keeper
python3 -B surfing/fused/aperture.py --cell keeper_layout
python3 -B surfing/fused/lut.py
python3 -B surfing/fused/skew.py
python3 -B surfing/fused/skew.py --spine 1.15 --witness-only
python3 -B surfing/fused/drivers.py
python3 -B surfing/fused/waveforms.py
python3 -B -m unittest discover -s surfing/fused
```

The first command compares the original matrix and the aligned two-level
adder on ten words. Save the 65-launch TT control before running the
same sequence on the schematic and extracted keeper versions at each
corner. The four isolated sweeps
check both matrices. The lookup tables go under `keeper/` in the build
directory. The last three simulation commands use the sibling
[`wave-eda`](../../../wave-eda/surfing/native/results/) and
[`wave-array`](../../../wave-array/surfing/optimized.py) checkouts.
The plotter checks four driver traces against the saved measurements
and writes `waveforms.svg` in the build directory.
Use `--read` with a simulation command to check saved decks and
remeasure existing binary traces. The unit tests check the saved
evidence and the conductive paths for all 27 complete or partial
input combinations without running ngspice.
