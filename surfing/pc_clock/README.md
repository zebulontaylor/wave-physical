# Generate eight latch strobes from the PC clock

[`source()`](__init__.py) emits an open-loop SKY130 HD delay line for the
[PC-only core](../../../wave-rv32/surfing/pc_only/core.sv). Supply `clk`,
`vdd`, ground `0` and the [HD transistor models](../reference/hd.py).
One rising edge enters 82 noninverting delay cells. Each output takes
an earlier tap AND the inverse of a later tap. This generates eight
positive pulses without a separate fast input. The line runs on every
PC edge, including stalls. The core must still qualify the pulses.

The TT input has a 40 ns period, 50% duty cycle and 100 ps linear ramps.
Times below are measured from its rising 50% crossing. The
[physical targets](__init__.py) advance `receive` to 11,500–12,200 ps
and widen `write_window` to 31,800–32,650 ps to allow time for the
downstream gates. The other targets follow the
[logical windows](../../../wave-rv32/surfing/pc_only/CONTRACT.md).
[windows.json](windows.json) provides all measured TT 50% crossings and
20–80% slews for the static timing check.

## Load and calibration

The [fixture](bench.py) places 6 fF on each raw output except
`write_window`. That pin drives 2 fF of wire and the B input of an
`and2_1` with acceptance held high. The local gate drives the commit
and row buffer branches from the [RF bench](../../../wave-rv32/surfing/pc_only/physical/bench.py).
One selected row, 30 other row-enable inputs and 32 latch gate pins
per branch use the corresponding corner's Liberty loads. The model
includes the six gates and buffers through `cg` and `g`. Those two
outputs see lumped loads. The test omits the latches, reset and
stall transitions, transmitter trees, PC fanout and extracted wires.
Data and control timing need separate checks.

The [fit](fit.json) starts with a stage count per interval based on
410 ps per stage. It measures all 16 crossings, corrects each interval
by its own error divided by 8.1 ps/fF and distributes the resulting
load over the segment on a 0.25 fF grid. The largest residual fell
from 353.597 to 22.371 to 1.763 ps. A 15 ps maximum integration step
limits how precisely to interpret that residual. The 98 timer cells
occupy 910.8736 µm² before placement. The 1,965 fF of internal shunts
include effective wire and trim capacitance. No capacitor implementation
or layout establishes their area, precision or matching.

## Consecutive slots

The [measurements](results.json) use the same TT shunts at three CPU
periods. Each run checks two consecutive CPU edges. The timer and
RF gate energy columns integrate the second interval so the delayed
falling edge of the prior slot contributes. The RF gate column covers
the six gates through the selected row and their loads. Neither column
includes the ideal clock source, the global PC clock tree or data.

| Corner | Period (ns) | Largest scaled error (ps) | Rearm slack (ps) | Timer (pJ) | RF gates (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT 1.8 V 25 °C | 40 | 1.771 | 6,772.755 | 10.753 | 1.059 |
| FF 1.95 V −40 °C | 26 | 256.935 | 4,657.332 | 12.551 | 1.247 |
| SS 1.4 V −40 °C | 192 | 2,390.159 | 30,886.891 | 6.317 | 0.572 |

At each corner the [checker](check.py) observed one complete pulse per
slot on all eight outputs and three RF nodes at 10%, 50% and 90% of
supply. It requires 20 ps between the successive nonoverlapping gates
at the 10% level, and at least 20 ps of simultaneous 90% high on the
two overlapping pairs. Rearm slack is the time after all 11 outputs
return below 10% until the next CPU edge, less 20 ps. The internal
delay line remains active past that edge. Its final tap spends at
least 14,333 ps below 10% before the next pulse reaches it.

| Corner | Return and write overlap (ps) | Commit and row overlap (ps) | Row rise minus commit rise (ps) | Row fall minus commit fall (ps) |
| --- | ---: | ---: | ---: | ---: |
| TT | 530.336 | 586.349 | 46.227 | 123.988 |
| FF | 334.472 | 363.523 | 35.949 | 80.809 |
| SS | 2,770.138 | 2,970.958 | −77.580 | 481.187 |

Overlaps are minima across the two slots. Skews use the first 50%
crossings. At SS the row opens before the commit latch, which can
expose the prior value during writeback. The scaled error compares
each measured edge with its TT target multiplied by the CPU period
ratio. The substantial FF and SS errors mean a period change alone
doesn't establish compatible data arrival, stall control or capture.
The [RF replay](../../../wave-rv32/surfing/pc_only/physical/replay.py)
can use the sampled write strobes with a specified data delay.

## Reproduce

Run from `wave-physical` with the sibling `wave-rv32` checkout,
[ngspice with KLU](../README.md#reproduce) and `SKY130HD` pointing
to OpenROAD's `test/sky130hd` directory. The live run writes
`fit.json`, `windows.json`, `results.json` and the raw traces to a
new directory. It also writes `write.tsv` with the final TT fit and
`{tt,ff,ss}/write.tsv` with the first slot from each pair. Each TSV
holds the original samples of both writeback channels in volts with
time in ps relative to the first CPU edge. The replay option checks
the deck text and reads existing traces. The offline test only needs
the repository files.

```sh
work=$(mktemp -d)
nice -n 15 python3 -B -m surfing.pc_clock.check "$work"
python3 -B -m surfing.pc_clock.check "$work" --replay
python3 -B -m unittest surfing.pc_clock.test_clock
```
