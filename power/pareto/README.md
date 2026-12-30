# Energy per tile with three waves in flight

At 1,900 ps, `tile_k3b` uses an estimated **17.40% less energy per tile**
than `pipe4` and captures one cycle sooner. At 1,910 ps, it uses **10.04%
less** than `pipe3` at equal latency. Both rates apply to the typical
corner only. The wave has **no fixed-phase window at ±5% variation**.

| Period | Layout | Million tiles/s | Capture latency | Internal (mW) | Switching (mW) | Leakage (nW) | pJ/tile |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1900 ps | [`pipe4`](results/grid/registered/point.json) | 526.32 | 7.60 ns | 14.603 | 8.499 | 6.751 | 43.893 |
| 1900 ps | [`tile_k3b`](results/grid/wave/point.json) | 526.32 | 5.70 ns | 11.107 | 7.975 | 6.688 | 36.257 |
| 1910 ps | [`pipe3`](results/registered/point.json) | 523.56 | 5.73 ns | 12.720 | 8.382 | 6.221 | 40.304 |
| 1910 ps | [`tile_k3b`](results/wave/point.json) | 523.56 | 5.73 ns | 11.049 | 7.934 | 6.688 | 36.257 |

Each routed tile accepts the same 64-bit operands every cycle. One
completed tile contains four unsigned 10-bit dot products. The [timing
sweep](../../../wave-eda/variation/pareto/README.md) uses zero capture phase,
20 ps uncertainty and a source error of 5 ps plus 1000 ppm, rounded up
separately for each full and half period. The activity uses nominal
propagation delays at 25 °C and 1.8 V.

* On the [100 ps grid](results/grid/summary.json), 1,900 ps is the only
  wave setting in the 1,819–1,910 ps TT window. It leaves 20 ps of
  next-wave hold margin. The four-stage pipeline has 113 ps of setup
  margin at the same rate. With ±5% data variation and another 20 ps
  differential skew, only `pipe4` passes here, with 6.438 ps to spare.
* On a [1 ps grid](results/summary.json), 1,910 ps is the only common
  setting for `pipe3` and `tile_k3b`. It leaves zero spare setup margin
  on the pipeline and zero spare hold margin on the wave after the
  nominal budgets. Neither passes at this period under ±5% variation.

## Where the energy goes

The three energy columns below sum to each total before rounding.
Clock load sums capacitance on the routed clock-buffer outputs.

| Layout | Clock load (fF) | Clock (pJ) | Sequential (pJ) | Combinational (pJ) |
| --- | ---: | ---: | ---: | ---: |
| `pipe4` at 1900 ps | 1827.5 | 7.865 | 26.523 | 9.505 |
| `pipe3` at 1910 ps | 1870.6 | 7.906 | 22.638 | 9.760 |
| `tile_k3b` at either period | 644.8 | 2.940 | 8.613 | 24.704 |

The wave's 1,104 data delay cells account for 13.577 pJ of combinational
energy. The `pipe4` midpoint banks contain 188, 88 and 60 flops and use
10.012, 4.774 and 3.201 pJ respectively. The `pipe3` banks contain
200 and 68 flops and use 10.610 and 3.648 pJ. These figures are already
included in the totals. Removing intermediate state cuts clock energy by
about 5 pJ per tile. It also increases combinational activity. The wave
shows 252,537 receiver D transitions versus 190,787 on `pipe4` and
238,857 on `pipe3`. All four runs show 177,101 output Q transitions.

The [power model](../README.md#what-the-estimate-includes) covers the
routed logic, delays, launch and capture flops, all midpoint banks and
the local clock trees. It excludes clock generation, off-tile drivers,
added output loads, calibration and stall buffers. The test uses every
slot. Digital SDF pulse filtering and the Liberty tables limit the
accuracy of the estimate.

## Verify the comparison

Run from `wave-physical` with the sibling checkouts.

```sh
python3 -B power/pareto/eligible.py
python3 -B power/pareto/energy.py
python3 -B power/pareto/energy.py --folder power/pareto/results/grid
python3 -B -m unittest discover -s power/pareto
```

The gate checker verifies 10,000 consecutive launches, all intermediate
captures, all 400,000 receiver D samples and the 40-bit Q answers at the
specified launch index. The energy checker regenerates the expected Q log
and checks its hash. Pin counters cover results 1 through 9,994 from
0.95 periods plus 1 fs after the first valid capture. At that point
the launch bank holds word 3 on the three-cycle layouts and word 4 on
the four-cycle layout. The checker accounts for this offset and
integrates a separate D trace for every receiver during measurement.

The replay checks switching against transitions and capacitance for
1,349 driven nets on `pipe3`, 1,421 on `pipe4` and 2,169 on `tile_k3b`.
Activity covers 4,502, 4,711 and 5,846 cell pins respectively. OpenSTA
accumulates leakage in binary32. For the 2,182-cell wave, the sum of
the printed individual leakage powers differs from the reported total
by about 15 ppm. The checker bounds this difference by half a binary32
spacing at the total per addition and checks the group totals within
10 ppm.

## Repeat the gate runs

Prepare the [routed trials](../../pareto/route/README.md) and set
`SKY130HD` as in the [setup guide](../../README.md). Use
`pareto/gate/preflight.py` once for each trial missing from `build/gate`.
Generate a single instrumented case per export and keep these exports
until measurement completes.

```sh
python3 -B pareto/gate/prepare_depth.py pipe3 pareto_power_pipe3 tt:1910 --power
python3 -B pareto/gate/prepare_depth.py tile_k3b pareto_power_tile_k3b tt:1910 --power
python3 -B pareto/gate/prepare_depth.py pipe4 pareto_power_pipe4_grid tt:1900 --power
python3 -B pareto/gate/prepare_depth.py tile_k3b pareto_power_k3b_grid tt:1900 --power
for trial in pareto_power_pipe3 pareto_power_tile_k3b pareto_power_pipe4_grid pareto_power_k3b_grid
do
    ../wave-lab/scripts/cae.sh wave-pareto "$trial" || exit $?
done
```

Use the four printed log directories in the same order below. Each
measurement writes the per-pin counters, capacitances, power tables,
`point.json` and the pair's `summary.json` under `build/power/pareto`.

```sh
python3 -B power/pareto/energy.py --measure build/vcs/run.PIPE3 build/vcs/run.WAVE1910
python3 -B power/pareto/energy.py --measure build/vcs/run.PIPE4 build/vcs/run.WAVE1900 --folder build/power/pareto/grid
```
