# Compare supply energy for two registered 2×2 tiles

**The [stress run](../../../wave-lab/reports/surfing/MEASUREMENTS.md#routed-launch-and-capture)
disqualifies the 624 ps setting.** Rail `n379` missed reset. The comparison
below diagnoses energy use on the six passing products.
The [six-stage pipeline](PIPE6.md) also failed the transistor-level
timing screen at its 1,379 ps gate setting. It has a separate record.

On those six matrix products, the [surfing tile](../readout/REGISTERED.md)
used **15.46× as much supply energy per completed tile** as `pipe2d`.
It accepted inputs 3.82× as often. In three cycles with the pipeline
full, the surfing tile drew 11.79× as much energy per cycle. The
[measured currents](results.json) cover these TT bursts at each
design's own clock period.

| TT measurement | `pipe2d` | Registered surfing tile |
| --- | ---: | ---: |
| Launch period (ps) | 2,385 | 624 |
| Useful launches + drain clocks | 6 + 2 | 6 + 3 |
| Valid 40-bit outputs | 6 | 6 |
| Burst energy (pJ) | 163.96 | 2,534.31 |
| Burst energy per completed tile (pJ) | 27.33 | 422.39 |
| Mean energy per occupied cycle (pJ) | 23.95 | 282.32 |
| Mean for occupied cycles with a changed input (pJ) | 29.79 | 285.16 |
| Mean power during occupied cycles (mW) | 10.04 | 452.44 |
| Mean power across the burst and tail (mW) | 8.41 | 325.25 |
| Highest sampled VDD power (mW) | 51.14 | 609.07 |

Both circuits return all 240 expected bits. For `pipe2d`, the 40 ports
hold each result together from 5,792.5 to 7,370 ps after launch.
The fixed read at 6,916.5 ps lies inside that interval. The smallest
guarded timing margin is 150.561 ps of hold at the output bank. The
surfing tile's common interval spans 2,613.5–2,886.5 ps, with a fixed
read at 2,656 ps and 8.241 ps of guarded output hold.

## Project the cost at the same aggregate rate

Four independent `pipe2d` tiles could take turns every 624 ps if each
tile runs at 2,496 ps. Holding energy per operation and each lane's
activity fixed gives **38.38 mW** for the four pipelines together,
versus **452.44 mW** measured on the surfing tile during occupied cycles.
For cycles with a changing input the figures are **47.74 and 456.98 mW**.
The projection uses the pipeline's measured pJ per cycle divided by
624 ps. It assumes independent streams. Interleaving one stream changes
the transitions seen by each lane. The estimate omits distribution,
merging and the extra leakage time at the slightly slower per-lane rate.

Reaching two to four times pipeline energy would require 47.90–95.79 pJ
per occupied cycle, 59.58–119.16 pJ when the input changes, or
54.65–109.31 pJ per result with this burst's fill and drain.
The largest instantaneous sample depends on the 5 ps step. The burst
means divide by the full 19.495 ns and 7.792 ns observation times.

## What the energy includes

Both transients use TT at 1.80 V and 25 °C, ngspice with a maximum
step of 5 ps, 80 ps linear clock and data ramps and 6 fF on each of
the 40 routed output ports. The first clock rises at 200 ps. Data
transitions center 135 ps before the next rising edge. Both tiles use
the [same six launches](../readout/registered.py), including an immediate
repeat. After the sixth launch, the inputs hold the final word for two
more clocks on `pipe2d` and three on the surfing tile. The clocks run at
the periods in the table. The high times are 1192.5 and 303 ps respectively.

**Burst energy** integrates `−1.8 × I(Vdd)` from the DC operating point
to 2600 ps after the last rising edge. It includes pipeline fill, extra
clocks, the final settling interval and all six completed matrix products.
The normalization counts two identical consecutive results as two tiles.
Each root interval ends one period after its rising edge. The remaining
215 ps on `pipe2d` and 1,976 ps on the surfing tile contribute 0.002 and
317.356 pJ respectively, already included in the totals.
Initial states come from the model's DC solution. The surfing receivers
also have a clear pulse.

**Occupied cycles** cover root edges 3 through 6, counting the first
edge as 0. In each of the three intervals both circuits accept a useful
input and clock a valid result into the output register. These intervals
contain different output words because the capture depths differ. On
cycles 3 and 4 the input changes and surfing draws **9.57×** the pipeline
energy per cycle. Cycle 5 repeats the input, reducing pipeline energy
to 12.27 pJ while surfing still draws 276.66 pJ. The ratio depends on
the traffic. This short sample cannot establish long-run power at equal
throughput.

The integral includes switching and leakage from the modeled supply,
including the on-tile clock trees. Ideal sources drive the clock and data
ports. Their delivered energy, external drivers, power distribution,
validity logic and stalls are outside the comparison. In particular,
the [surfing clock](../readout/registered-tile.json) drives 162.297 fF
of root wire and 24 buffer inputs. The pipeline drives 32.933 fF of
root wire, one buffer and one diode.

## Physical and functional checks

The [pipeline deck](pipe.py) connects all 1,190 cells on the
[2385 ps route](../../pareto/gate/results/pareto_pipe2d_floor.json).
It includes the 14 clock dummy loads and 19 antenna diodes. It retains
4,680 wire resistors, 5,196 grounded capacitors and 6,280 distinct
coupling capacitors from the SPEF. The [registered surfing tile](../readout/REGISTERED.md)
uses the same distributed wire conversion. Both runs share the
[HD schematic models](../reference/README.md#model-the-cells-and-wires)
and BSIM4 cards. The HD approximation uses regular NFETs for four DFF pass
devices, estimates junctions and omits internal wiring capacitance.
The generated surfing cells use their own transistor and parasitic views.
Neither run models supply drop or local variation.

The [checker](measure.py) evaluates the mapped logic between registers
to predict the 84 midpoint bits and checks the final word with the
independent [matrix product](../../../wave-array/surfing/graph.py).
It checks every transition of all 64 input sources and counts eight
complete pulses at each of 188 local clock pins, including drain.
At each valid local clock it checks D, then reads Q at 90% of that
root clock period. It checks each half-supply Q transition between
successive reads against its local clock and expected bit change.
The two drain clocks add two launch-bank checks and one midpoint check
per bit. The totals cover 512 launch, 588 midpoint and 240 output bits.

At each local 50% rising clock, the setup and hold tests use the
contiguous sampled D interval below 10% or above 90% of supply. The
[launch](launch-limits.json) and [remaining](../readout/registered-limits.json)
flops have different TT Liberty tables. Each bank uses its observed
20–80% slew range rounded up to a 5 ps grid for the upper limit.
Partial data excursions still truncate the sampled D interval.
Both tiles use the same [output guard](../readout/README.md#timing-checks)
of 44 ps on setup, 38 ps on hold and 26 ps on each clock phase in
addition to the Liberty constraints. The pipeline applies these guards
to all three banks.

## Reproduce

From `wave-physical`, run the offline check with Python 3.10+.

```sh
python3 -B surfing/matched_power/energy.py
python3 -B -m unittest discover -s surfing/matched_power
```

The check reads [results.json](results.json) and reintegrates both
compressed current traces. Each `.iv.gz` file contains little-endian
pairs of doubles for time in ps and signed `I(Vdd)` in A. The SHA-256
covers the decompressed bytes. The checker interpolates the current
at the clock boundaries and sums trapezoids with the sign preserved.
It independently integrates the unsplit samples to check the total.
It also verifies the registered surfing pin record and recomputes
pipeline margins from the saved extrema. Checking every pipeline
pin again requires the original raw trace.

For live runs, keep the original `build/trials/pipe2d` and
`build/surfing/registered_route/tile_reg` routes. Use
[ngspice with KLU](../README.md#reproduce). The first run fetches the
HD model files, including the
[clock dummy](https://github.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/blob/9cb2d7cb8ed4619094263614039a61b6b2d22a88/cells/clkinv/sky130_fd_sc_hd__clkinv_1.spice).
Run each transient in a new directory.

```sh
work=$(mktemp -d)
nice -n 15 python3 -B surfing/matched_power/pipe.py "$work/pipe" --simulate
nice -n 15 python3 -B surfing/readout/registered.py \
  build/surfing/registered_route/tile_reg "$work/tile" \
  --period 624 --high 303 --phase=-135 --simulate
python3 -B surfing/matched_power/energy.py --record "$work/pipe" "$work/tile" --out "$work/comparison"
```

The final command expects the original registered tile deck and sample
hashes. It writes the two current traces and `results.json` under
`$work/comparison`. A different simulator build can change the raw
samples. Set [`SKY130HD`](../../README.md#map-and-time-the-designs) to
include the launch Liberty extraction check in the unit tests.
