# Drive a surfing pipeline from one clock

[The generator](chain.py) sends the clock through pairs of SKY130
inverters. At tap `j`, a [NAND and inverter](chain.spice) combine the
local clock with its delayed complement five inverters farther down
the chain. The rising clock starts the pulse and the first falling
input ends it. With `short=True`, tap zero uses three inverter delays
instead. This gives the [transmitter](../io/io.spice) a shorter launch
pulse. Different logic stages share the same traveling clock edges.

The [original surfing circuit](https://www.cs.ubc.ca/~mrg/mypapers/micro03.pdf#page=10)
uses GasP handshakes to maintain pulse separation in a ring. This
feed-forward chain carries the wider clock waveform between stages
and shapes each pulse locally. It has no feedback to keep successive
waves apart. Narrow clock phases and accumulated duty distortion can
still truncate or suppress a pulse.

## Connect the timing taps

Run from `wave-physical` and include `surfing/and.spice` and
`surfing/pulses/chain.spice` in the SPICE deck. The following Python
fragment emits 17 taps for a transmitter and 16 logic levels.

```python
from surfing.pulses.chain import spine

body = spine(17, root="clk", prefix="f", short=True)
```

Connect `clk` to the clock source and `vdd` to the positive supply.
The first tap is `f0` and the last is `f16`. Each stage has two
inverters, a two-input NAND and an output inverter, for ten transistors
per tap. Two extra inverter pairs carry the final falling edges and
four inverters load the otherwise unused endpoints. The total is
`10 * depth + 16` devices before distribution and data circuitry.

The default chain uses 0.8 µm NMOS and 1.6 µm PMOS in each delay
inverter. Output inverter widths are 2.4 and 4.8 µm. Each delay or
tap output has 1 fF of wire capacitance. The caller supplies the
external loads. For local groups, `loads=[2, 4, 3]` on a three-tap
chain adds 10, 0 and 5 fF to compensate for missing gates relative
to four dual-rail cells per tap. A group of five to seven cells
increases the output inverter width in proportion to the count.
The 5 fF per cell used here is a load estimate. Larger groups use
a separate [fanout tree](../tree/).

## Track successive edges

[The timing table](results.json) records absolute half-supply rise
times, high widths at half supply and 20–80% rise times in ps. Its
`nominal` cases drive 20 fF per tap at 50% duty. Four clock edges
with 30 ps linear transitions produce four pulses at each of 32 taps.
With a tail delay greater than two periods, three waves overlap.

| Corner | Period (ps) | Median hop (ps) | High widths (ps) | Root to tap 31 (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 1000 | 85.08 | 238.1–243.5 | 2713.4 |
| FF, 1.95 V, −40 °C | 700 | 54.91 | 154.2–157.9 | 1750.8 |
| SS, 1.40 V, −40 °C | 3000 | 249.96 | 742.6–759.0 | 7938.5 |

The `early` and `late` cases shift the threshold magnitudes of both
transistors in each of the first 32 inverters by −25 or +25 mV using
BSIM4 `delvto`. The four root offsets are 0, +20, −20 and 0 ps. High
times alternate between 40% and 60% of the nominal period. All taps
retained four pulses. The last tap arrived 2662–2771 ps after its
root at TT, 1723–1782 ps at FF and 7613–8321 ps at SS. These are
combined deterministic stresses. They have no associated probability.

## Distribute the pulse

The `short` case has 17 taps. Each drives two branch inverters and
eight leaf inverters. One output has a 10 µm pin wire and 3 fF load.
The other 63 slots use lumped wire and pin capacitances. This models
a bank of timing inputs without switching the arithmetic. The table
compares the first launch pulse at the transmitter pin with the 16
following pulses at logic pins. Delays are relative to the same
root clock edge, all in ps.

| Corner | TX rise | TX width | Median logic width | Last logic rise | Lowest TX peak / VDD |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT | 207.5 | 146.3 | 251.9 | 1565.1 | 0.936 |
| FF | 136.0 | 92.2 | 160.3 | 1011.7 | 0.910 |
| SS | 532.5 | 560.2 | 851.0 | 4518.5 | 1.003 |

The `pulses` rows contain tap crossings before distribution. Use the
`leaves` rows for downstream timing. At SS the launch pin overshoots
its supply. The supply is ideal and these are schematic estimates.

[Changing the widths](sizing.json) of all delay inverters to 0.95 µm
NMOS and 1.90 µm PMOS shortens both the hop and the launch pulse.
In this `faster` case, the transmitter pin reaches just 88.8% of supply
at TT and 83.9% at FF. Both miss the 90% peak check. This failure
belongs to the specified capacitive load. A different transmitter
or fanout requires its own measurement.

The [tapered generator](sizing.py) keeps the first two inverter
pairs at their original sizes. This restores the launch peak to
93.6% at TT and 91.0% at FF. The remaining pairs use the larger
devices. Past the transition, hops measure about 79.3, 49.7 and
244.6 ps at TT, FF and SS. The transition itself matters. At SS
the measured hops from tap 1 to 2 and from tap 2 to 3 are 259.8
and 240.3 ps on the first wave.

The shorter schedules use the same loading and inverter sizes.
Each dataset covers four complete launches at the indicated
intervals, including the shorter pulse at the first tap.

| Timing table | Taps including TX | TT (ps) | FF (ps) | SS (ps) |
| --- | ---: | ---: | ---: | ---: |
| [`sizing.json`, `tapered`](sizing.json) | 17 | 1000 | 700 | 3000 |
| [`fanout.json`, `tapered`](fanout.json) | 15 | 850 | 600 | 2600 |
| [`fused.json`, `tapered`](fused.json) | 12 | 800 | 550 | 2300 |

The [inverter sweep](widths.json) holds the first two pairs fixed
and increases the remaining NMOS widths, with PMOS widths twice as
large. The `fanout` and `regular` rows use the 15- and 17-tap schedules
above. These are separate circuits. The measurements do not assume
an on-chip size selection mechanism.

For the first 15-tap launch, the table gives the median delay
between consecutive pins starting at tap 3. Keep the individual
times for replay because the first three hops differ.

| Later inverter NMOS width (µm) | TT (ps) | FF (ps) | SS (ps) |
| --- | ---: | ---: | ---: |
| 0.99 | 77.53 | 49.32 | 240.73 |
| 1.05 | 75.70 | 47.79 | 232.42 |
| 1.15 | 73.27 | 45.85 | 220.09 |

The [shorter interval test](cadence.json) uses the 1.15 µm variant
with 15 taps at 800, 550 and 2300 ps. These intervals apply to the
timing chain. Determining whether the arithmetic can accept another
launch at those times requires data and receiver checks too.

The [12-tap variant](keeper.json) uses those same intervals and
1.15 µm inverters after the launch section. The first pulse reaches
its final pin 1039.75, 659.47 and 3023.76 ps after the root at TT,
FF and SS respectively. This deck models timing distribution only.

At [2450 ps SS](fanout_ss_2450_1_15.json), the same network still
delivers the first pulse to the last pin 3684 ps after the root.
Compared with 2300 ps, a two-period sample moves 300 ps later.
That helps setup but reduces the margin against the next launch.
The period change does not require different transistor widths.

Two further FF runs retain the 550 ps interval. Widening the later
inverters to [1.25 µm](fanout_ff_550_1_25.json) and
[1.35 µm](fanout_ff_550_1_35.json) reduces the median hop after tap
3 to 44.79 and 43.35 ps respectively. The same 1.35 µm design gives
68.84 ps at [800 ps TT](fanout_tt_800_1_35.json) and 201.03 ps at
[2450 ps SS](fanout_ss_2450_1_35.json). Its SS hop from tap 1 to 2
is 286.75 ps. Upsizing the later inverters increases the load at
the transition between sizes.

## Measure skew through 16 dual-rail buffers

The [connected trials](tracking.json) launch `010110` using the first
tap of an 18-tap chain. A static input changes one quarter period
before the relevant root edge. The transmitter drives a real
[dual-rail buffer](../cells/dual.spice) with 21 fF extra capacitance
on the true rail and 1 fF on the false rail. This makes the true event
later. Each buffer drives the next and 7 fF per rail. The final load
is 12 fF per rail.

The first tap drives the transmitter and 10 fF. Taps 1–16 drive one
buffer each plus 15 fF. The control grounds all buffer assist inputs
and loads those taps with 20 fF instead. The last tap carries 20 fF
in both trials. Phase is data rise minus the next tap's rise, so
input phase refers to tap 1 and output phase to tap 17. The control
uses the same phase convention even though it ignores the pulses.

The span is the largest phase minus the smallest across all six
launches. The assisted transit from the transmitter to the last
buffer exceeds one period for each word. The data path therefore
carries two words at once. Input spans refer to the assisted case.
The TT and FF controls differ by less than 0.1 ps at the input.

| Corner | Input span (ps) | Assisted output span (ps) | Unassisted output span (ps) |
| --- | ---: | ---: | ---: |
| TT | 34.292 | 2.876 | 86.074 |
| FF | 23.367 | 1.214 | 53.577 |
| SS | 107.283 | 211.221 | No output pulses |

At SS the first true pulse in the control reaches only 89.6% of
supply at relay 3 and disappears below half supply by relay 9. Neither
rail reaches half supply at relay 16. With assistance, all six events
arrive in order. Their phases spread out as the first pulses on each
rail arrive later than subsequent events. Considering only the last
four launches gives a 57.8 ps output span and hides the startup cost.

[Reducing each buffer load by 2 fF](loading.json) leaves 5 fF
in addition to the downstream gate and 10 fF at the terminal.
The SS control now delivers all six events. This load improves
SS phase correction but increases the output spread at TT and FF.
The same load applies across all three corners.

| Corner | Input span (ps) | Assisted output span (ps) | Unassisted output span (ps) |
| --- | ---: | ---: | ---: |
| TT | 34.307 | 6.981 | 85.094 |
| FF | 23.366 | 10.007 | 54.281 |
| SS | 107.288 | 26.419 | 304.410 |

## Reproduce the transients

Run from `wave-physical` with Python 3.10 or newer. Check the
saved deck hashes, timing tables and negative controls offline
with the standard library.

```sh
python3 -B -m unittest discover -s surfing/pulses
```

To regenerate the tables, install ngspice and use the
[pinned SKY130 transistor models](../README.md#reproduce).
The saved runs used ngspice 45.2. Each command writes to
`build/surfing/pulses/`.

```sh
python3 -B surfing/pulses/rebuild.py --jobs 2
python3 -B surfing/pulses/fused.py
python3 -B surfing/pulses/fanout.py
python3 -B surfing/pulses/widths.py
python3 -B surfing/pulses/cadence.py
python3 -B surfing/pulses/keeper.py
python3 -B surfing/pulses/profile_case.py fanout ss 2450 1.15
python3 -B surfing/pulses/profile_case.py fanout ff 550 1.25
python3 -B surfing/pulses/profile_case.py fanout ff 550 1.35
python3 -B surfing/pulses/profile_case.py fanout tt 800 1.35
python3 -B surfing/pulses/profile_case.py fanout ss 2450 1.35
```

[The rebuild script](rebuild.py) retains the failed SS data
control and its pulse counts. The [strict checker](measure.py)
stops assigning word indices at a runt or missing pulse.
The lighter-load and shorter-period runs [share model cards](../tile/shared.py)
across transistors with the same geometry bin.
For diagnostics inspect the corresponding `.sp`, `.log` and
`.dat` files. Each accepted pulse crosses half supply in both
directions, reaches 90% of supply and returns below 10% before
the next pulse. Crossing times use linear interpolation. The
nominal 32-tap case uses a 2 ps maximum step. Other cases use
4 ps at TT, 3 ps at FF and 9 ps at SS. Small differences near
the timestep require a finer simulation before setting a margin.
