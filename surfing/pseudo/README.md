# Align a dual-rail pulse with a static AND gate

The [relay](relay.spice) requires the true or false input pulse to overlap
the local timing pulse. Each rail uses a static NAND
and an inverter. The relay has no feedback. Data arriving before the tap
waits for it, and a pulse that ends before the tap can disappear entirely.
The five arithmetic gates of the [two-bit adder](../arithmetic/README.md)
keep their original self-resetting, pulse-assisted logic.

This uses the noncritical-path timing rule from
[Winters and Greenstreet, §5.2 and Fig. 11](https://www.cs.ubc.ca/~mrg/mypapers/async02a.pdf#page=8).
Their pseudolatch is a self-resetting domino AND. Here the static pull-ups
restore the NAND output as soon as either input goes low. Their small
width slows the trailing edge enough to pass a pulse along a relay chain.
The next tap limits the accumulated widening.

`psbuf` has the same pin order as [`sbuf`](../cells/dual.spice).
Each data rail drives 3 µm of gate width, split between a 2.58 µm NMOS
and a 0.42 µm PMOS. Each relay's timing input drives two 0.8 µm NMOS
and two 0.42 µm PMOS.
Matching total widths does not guarantee identical capacitance. The
[ngspice decks](run.py) drive those gates directly with the
[loaded timing chain](../pulses/chain.py) from one external clock.

## Dot product with shared transmitters

The [four-product test](dot4.json) sent six words through the
[shared-transmitter network](fanout.py) at TT, 850 ps apart. Its 15
taps drive a transmitter level and 14 logic levels. The timing inverters
use 0.8 µm NMOS widths on the first two pairs and 0.95 µm on the rest.
Each of 143 relays uses `psbuf`. The other 238 gates use the original
surfing arithmetic cells.

The held results were `0, 900, 123, 552, 471, 471`. All six reads
two periods after launch had at least 107.5 ps of margin at 10% and
90% of supply. Across 858 relay events the smallest overlap of a data
input and its timing leaf was 111.158 ps, on gate 423 at launch 0.
Relay outputs rose 61.269–71.946 ps after their own leaf.

On each new launch after the first, at least 11 arithmetic gates
still had an active output from the previous word throughout the input
rise interval. At least seven had yet to fire. The last new input rose
at least 237.268 ps before the first old result bit. The supply
delivered 496.71 pJ over the run, or 82.79 pJ per dot product.

## Two-bit additions

All 16 operand pairs produced the expected three-bit sum and all 22
receiver transitions in each [nominal adder run](results.json) with
`psbuf`. Each corner uses its own launch period. Q is read two periods after launch.
The table gives the smaller distance to the ends of the sampled interval
where all three bits are within 10% of the correct supply rail. The
overlap measures how long the result and the next half-adder outputs
are high together at half supply. Times are in ps.

| Corner | Period | Q changes after launch | Minimum Q margin | Minimum overlap |
| --- | ---: | ---: | ---: | ---: |
| TT, 1.8 V, 25 °C | 550 | 932.50–971.39 | 96.5 | 89.26 |
| FF, 1.95 V, −40 °C | 360 | 584.66–608.98 | 88.5 | 70.37 |
| SS, 1.4 V, −40 °C | 1,600 | 2,773.08–2,873.42 | 229.0 | 302.71 |

At TT the [original circuit](../arithmetic/README.md#check-the-stored-results)
had 115.64 ps of overlap and its latest Q change arrived 20.66 ps
earlier. The replacement preserves the tested launch rate at the cost
of some timing margin. The adder has receiver latches and no sampling flop.

The pulse checker looks for missing, extra and wrong-rail crossings
from startup through drain. Both rails must return below 10% between
words. Every active pulse must reach 90%. At every `psbuf` the active
data input must overlap its own timing tap and both must precede the
output rise. At TT the first of seven relay rows produced widths of
207.84–227.50 ps. The sixth produced 239.10–240.80 ps. Every data pair
had at least 294.24 ps between pulses at half supply.

Replacing the schematic relays alone with [extracted cells](../layout/relay.spice)
preserves all 16 TT results at 550 ps spacing. The latest Q change moves
to 1,013.30 ps and the Q margin drops to 52.5 ps. Minimum overlap falls
to 55.67 ps and supply energy rises from 5.16 to 5.74 pJ per launch.
The timing and arithmetic gates remain schematic and the data wires
retain their lumped loads.

### Separate the two timing effects

The phase test drives the four operand pairs directly with 180 ps
data pulses at TT. Send `3 + 1` four times, advancing the second
launch by 30 ps and delaying the third by 30 ps relative to the clock.
The table gives the largest residual per level after subtracting the
550 ps period. In the control, the five arithmetic gates have `fast`
grounded and a 3 fF load replaces each disconnected timing input.
All relay taps stay active.

| Timing assistance | After first logic level | After first relay row | After second relay row | Shared 90% result window |
| --- | ---: | ---: | ---: | ---: |
| Enabled | 46.07 ps | 2.02 ps | 0.20 ps | 772–906 ps |
| Arithmetic grounded | 59.76 ps | 8.69 ps | 0.83 ps | 799–900 ps |

Both final residuals are below the 4 ps maximum timestep. The relay
rows alone remove most of the launch spread. Arithmetic assistance
widens the observed result window by 33 ps.

At 300 ps spacing, both circuits passed five TT launches with
direct input pulses, including a repeated `3 + 1`. The shared result
window ran from 779 to 833 ps after launch with `sbuf` and from 795 to
859 ps with `psbuf`. That observation uses ideal input sources and
6 fF on each result rail. It does not test the receiver latches.

In the `late` runs, delay only the second of four `3 + 1` launches
by 200 ps at the original 550 ps spacing. Input `a1t` rises at 1,300 ps.
Its `psbuf` tap drops at 1,314.09 ps. The 14.09 ps overlap produces
no half-supply crossing on `axt` and that word is lost. The original
`sbuf` still passes four pulses but has no common 90% result window.

### Opposing data and timing shifts

The five-word stress test uses the transmitters and receivers. Launch
`0 + 0`, `3 + 3`, `1 + 0`, `1 + 1` and `3 + 0` at the original periods.
Apply the indicated threshold offset to both NMOS devices of each
evaluation stack. This includes each relay's tap-controlled NMOS in
`psbuf`. Shift the threshold magnitudes of the timing inverter pairs
in the opposite direction. The simulator reads back all 232 device
overrides before each shifted run. These fixed offsets model sensitivity,
with no assigned probability.

The table compares the minimum Q margins in ps. Both designs failed
the SS +25 mV test at the first launch. The initial transmitter tap
`f0` peaked at 1.239 V, below the 1.260 V threshold.

| Corner | Evaluation shift | Timing shift | `sbuf` | `psbuf` |
| --- | ---: | ---: | ---: | ---: |
| TT | 0 | 0 | 116.5 | 96.5 |
| TT | +25 mV | −25 mV | 134.5 | 119.7 |
| TT | −25 mV | +25 mV | 96.5 | 72.0 |
| SS | 0 | 0 | 221.0 | 229.0 |
| SS | +25 mV | −25 mV | Runt | Runt |
| SS | −25 mV | +25 mV | 101.0 | 85.0 |

In the three `ss_psbuf_driver` trials, increasing just the output
inverter on `f0` from 2.4/4.8 µm to 3.2/6.4 µm NMOS/PMOS restores
the missing margin. At +25 mV the lowest tap peak is 1.299 V and
the Q margin is 333 ps. The nominal and −25 mV Q margins stay at
229 and 85 ps. The wider inverter adds 2.4 µm of gate width and raises
nominal SS supply energy from 3.268 to 3.285 pJ per launch.
This change applies only to the SS adder trials in this paragraph.

Across both TT shifts, the largest absolute change in result rise
time was 19.63 ps with `sbuf` and 24.84 ps with `psbuf`, measured on
the same bit and launch against each circuit's nominal case. Early
data waits for the tap in `psbuf`, so the result depends more directly
on that tap's timing.

Integrating supply current from startup through drain and dividing by
five gives 9.61 and 5.23 pJ per launch at nominal TT with `sbuf` and
`psbuf`, respectively. At nominal SS those estimates are 7.18 and
3.27 pJ. They include timing, transmitters and receivers. They exclude
the ideal clock, data and clear sources.

## Device and area estimates

The [drawn relay](../layout/relay.json) measures 8.28 × 5.44 µm.
Splitting each 2.58 µm NMOS into two fingers gives 14 drawn devices.
The [layout-based area comparison](../area/FANOUT.md#price-changes-on-their-own-graphs)
finds a saving of 35.0336 µm² per relay, or 20,039.22 µm² for 572 relays.

For an independent packing comparison, the table uses the
[median folded estimate](../area/README.md#check-the-estimate)
for all custom devices on both sides. These are schematic estimates.
The adder includes its timing chain, transmitters and receivers. Dot and
tile estimates use the [shared-transmitter graph](../../../wave-array/surfing/optimized.py)
with the original distribution tree and padding. Their device counts cover
the held-input circuit. Their areas also include a launch and capture
register budget and local clock tree.

| Circuit | Relays | MOS with `sbuf` | MOS with `psbuf` | Folded µm² with `sbuf` | Folded µm² with `psbuf` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dual-rail relay | 1 | 26 | 12 | 40.04 | 25.02 |
| Ten-level adder | 34 | 1,274 | 798 | 2,210.87 | 1,700.38 |
| Four-product sum | 143 | 12,296 | 10,294 | 26,665.57 | 24,518.52 |
| 2×2 tile | 572 | 48,544 | 40,536 | 104,013.51 | 95,425.27 |

The [dot and tile inventories](areas.json) cover the same logic and
connectivity for each pair. The 2×2 area projection alone supplies
no timing evidence for that design.

## Reproduce

Run from `wave-physical` with the sibling `wave-array` checkout.
The unit tests and area recount use Python 3.10 or newer.
The transients use ngspice and the [pinned SKY130 models](../models.sha256).

```sh
python3 -B -m unittest discover -s surfing/pseudo
python3 -B surfing/pseudo/fanout.py --area
python3 -B surfing/pseudo/run.py --quick
python3 -B surfing/pseudo/run.py
python3 -B surfing/pseudo/fanout.py
```

The quick run checks 16 TT launches. All outputs go under
`build/surfing/pseudo/`. The full adder run checks 25 cases and writes
`results.json`. Four entries have `passed: false` for the two late-input
and two SS launch-tap failures described above. The command checks the
specific rejection reasons. It writes the decks, logs and per-test
measurements and removes the raw traces after reading them.
The dot-product run keeps the trace under `dot4_psbuf/`.
Use `--remeasure` on that command to check an existing trace.
