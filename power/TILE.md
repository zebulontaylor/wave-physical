# Energy per 2×2 tile

At TT and 3200 ps, the registered cut and the wave layout both deliver
312.5 million tiles per second with 6.4 ns latency. The estimated energies
are **27.484 and 27.508 pJ per completed tile**. The difference is under
0.1%. The model gives no clear energy advantage at this rate.

One [tile](../../wave-array/rtl/tiledcompact.sv) takes two 16-bit rows and
two 16-bit columns on every edge. Each of its four 10-bit sums uses four
unsigned 4-bit products. The comparison counts a tile only when all 40
output bits match the input launched two edges earlier.
The [three-wave comparison](pareto/README.md) checks the same arithmetic
at a three-edge latency against three- and four-stage pipelines.

## Equal throughput

| Corner | Period | Tiles/s | Layout | Internal (mW) | Switching (mW) | Leakage (nW) | pJ/tile |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| TT | 3200 ps | 312.5 M | [Registered](results/tile/pipe_tt_3200/point.json) | 4.562 | 4.026 | 4.414 | 27.484 |
| TT | 3200 ps | 312.5 M | [Wave](results/tile/wave_tt_3200/point.json) | 4.562 | 4.034 | 4.566 | 27.508 |
| FF | 2000 ps | 500 M | [Registered](results/tile/pipe_ff_2000/point.json) | 8.329 | 7.584 | 8.601 | 31.827 |
| FF | 2000 ps | 500 M | [Wave](results/tile/wave_ff_2000/point.json) | 8.293 | 7.632 | 10.427 | 31.851 |

Each pair uses the same 10,000 launches. At SS the [wave tile](../../wave-lab/reports/calibration/robust/validation/README.md)
needs 12,400–13,000 ps while the [registered cut](../../wave-eda/variation/results/compact_cut15_bounds.json)
needs at least 13,500 ps. There is no matched SS operating point under
the ±5% checks.

## Fastest guarded periods

The [eight operating points](results/tile/summary.json) compare the
registered `compact_cut15` and wave `tile_r3` layouts on a 100 ps grid.
For each corner, the table uses the shortest passing period for each
layout. Both return one completed tile per cycle after filling.

| Corner | Layout | Period (ps) | Million tiles/s | Power (mW) | pJ/tile |
| --- | --- | ---: | ---: | ---: | ---: |
| TT | Registered | 3200 | 312.50 | 8.589 | 27.484 |
| TT | [Wave](results/tile/wave_tt_3000/point.json) | 3000 | 333.33 | 9.169 | 27.508 |
| FF | Registered | 2000 | 500.00 | 15.913 | 31.827 |
| FF | [Wave](results/tile/wave_ff_1900/point.json) | 1900 | 526.32 | 16.764 | 31.851 |
| SS | [Registered](results/tile/pipe_ss_13500/point.json) | 13500 | 74.07 | 1.121 | 15.131 |
| SS | [Wave](results/tile/wave_ss_12400/point.json) | 12400 | 80.65 | 1.292 | 16.023 |

The wave tile gains 6.67% throughput at TT and 5.26% at FF with under
0.1% change in energy per tile. At SS, it gains 8.87% throughput and
uses 5.90% more energy per tile. The SS combinational group consumes
2.817 pJ more, including 2.799 pJ for the wave's data delays. Sequential
and clock energy together drop by only 1.925 pJ. Receiver D transitions
rise from 223,053 to 335,739 at SS.

The [timing model](../../wave-eda/variation/README.md) shortens early
data paths by 5% and lengthens late paths by 5%. It allows 20 ps timing
uncertainty, 20 ps extra differential skew and 5 ps plus 1000 ppm
source error. The launch check covers both polarities at all 64 input
pins, with a further 5% of the longest input wire delay deducted from
the margin. The activity comes from nominal SDF within each corner.
The three libraries use 1.8 V at 25 °C (TT), 1.95 V at −40 °C (FF) and
1.40 V at −40 °C (SS). Compare layouts within a corner.

## Where the TT energy goes

| OpenSTA group, pJ/tile | [Registered cut](results/tile/pipe_tt_3200/point.json) | [Wave tile](results/tile/wave_tt_3200/point.json) |
| --- | ---: | ---: |
| Sequential | 11.475 | 8.317 |
| Clock | 4.301 | 3.303 |
| Combinational | 11.709 | 15.888 |
| Total | 27.484 | 27.508 |

The registered cut stores 15 midpoint bits per dot product. Its 60
midpoint flops consume 3.288 pJ per tile. Removing them reduces the load
on the local clock buffers from 849 to 690 fF. The wave tile spends
4.026 pJ per tile on 208 delay cells and 0.163 pJ on three extra launch
clock buffers. These costs are included in the totals. Bit transitions
at the receiver D pins increase from 231,403 to 274,823 over the
measurement interval. Both Q banks make the same 177,129 transitions.

The boundary includes the launch bank, midpoint where present, logic,
delay cells, clock tree with dummy loads and the capture bank. There is
no extra output load or modeled source driver. The free-running test
uses every slot. Clock generation, the separate [sensor and calibration
controller](../../wave-lab/reports/calibration/README.md#clock-and-area-accounting),
clock bridge, tags and elastic storage fall outside both routed tiles.
The standalone sensor, controller and bridge add 1,506 µm² if charged
to a single tile. Their energy is unmeasured. These estimates cannot
establish energy per result through a stalled or recalibrating system.

## Verify the estimate

Run from `wave-physical` with the sibling lab and EDA checkouts. For
offline checks, Python 3.10+ suffices.

```sh
python3 -B power/tile.py
python3 -B -m unittest discover -s power
```

The [checker](tile.py) regenerates all 10,000 input and answer pairs from
the seed and directed prefix. It compares hashes of the packed input
and answer stream and of the actual Q samples from each run. The bench
reads each Q at 0.9 periods after the corresponding local receiver edge.
The [activity checks](README.md#what-the-estimate-includes) cover 9,996
steady-state periods and count glitches. The registered tile supplies
3,852 annotated cell pins and 1,133 connected outputs. The wave tile
supplies 4,084 pins and 1,281 outputs.

OpenSTA uses the local SPEF and the selected SKY130 HD Liberty. The
offline check recalculates each output's switching power from measured
transitions, voltage and capacitance, then verifies internal, switching
and leakage totals against the per-cell report. It retains OpenSTA's
Liberty estimates for internal and leakage power.

## Regenerate the measurements

Use the [registered compact cut](../route/README.md#replicate-a-mapped-kernel)
and the [208-cell wave tile](../../wave-eda/balance/robust/README.md)
with their saved mappings. From `wave-physical`, configure `SKY130HD`
and `sta` as in the [setup guide](../README.md). The estimator checks the
layout against the archived guarded bounds. A fresh extraction can change
the SPEF date. The checker hashes all other SPEF lines and requires the
same propagation and raw SDF hashes. A new layout needs a new timing
study.

For the matched typical corner, run these commands.

```sh
python3 -B gate/trial.py build/trials/compact_cut15/route/tiledcompact_pipe energy_cut_tt tt:3200:2 --power
python3 -B gate/trial.py build/trials/tile_r3/route/tiledcompact_wave energy_wave_tt tt:3200:2 --power
../wave-lab/scripts/cae.sh wave-gate energy_cut_tt
../wave-lab/scripts/cae.sh wave-gate energy_wave_tt
```

Pass the two printed CAE log directories to the estimator. Replace the
example names below. Each log directory includes the packed `power_q.log`
and transition counts in `power.log`. Keep the generated gate exports
until the estimator has read their raw SDF input checks.

```sh
python3 -B power/tile.py --measure build/vcs/run.PIPE build/vcs/run.WAVE
```

Inspect `build/power/tile/{pipe,wave}_tt_3200/point.json`. To repeat
the full comparison, use distinct export names for each additional case
below, run the CAE launcher and pass each resulting directory to
`--measure`.

| Route | Additional cases, one per export |
| --- | --- |
| `compact_cut15` | `ff:2000:2`, `ss:13500:2` |
| `tile_r3` | `ff:2000:2`, `tt:3000:2`, `ff:1900:2`, `ss:12400:2` |

Run `python3 -B power/tile.py --summarize` to write the eight-point
summary in `build/power/tile/summary.json`. Use
`python3 -B power/tile.py --folder build/power/tile` to replay it.
