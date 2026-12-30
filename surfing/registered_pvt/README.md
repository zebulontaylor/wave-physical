# Registered tile at three cell corners

The [registered tile](../registered_route/README.md) uses 64 transparent-low input
latches and 40 rising-edge output flops. Each input word drives four dot products.
The [bench](bench.py) keeps the same 1,984 cells, coupled signal SPEF, 6 fF
output loads and 80 ps clock and data ramps. It changes both device libraries,
the temperature, the supply and the HD timing constraints together.

All three runs use [eight extra clock loads](#why-add-eight-loads)
and the same 50,638 device and interconnect cards. Each passed all six
40-bit reads, 11,016 driver pulses and 19,224 gate-input pulses at its own
period, duty, input phase, capture edge and read delay. The stimulus uses
five distinct input words, one repeat and three extra clocks holding the
last word. Rates cover launches during the burst, excluding drain.
The [nine-word TT stress test](#nine-word-tt-stress-test) fails the internal
reset check at the same setting.

| Device corner | Period / high / data phase (ps) | Capture | Million tiles/s | Common Q after launch (ps) | Read (ps) | Guarded setup / hold (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [FF 1.95 V −40 °C](ff595.json) | 595 / 255 / −130 | `n+2` | 1681 | [1675.5–2043.5](ff595-pins.json) | 1885 | +46.377 / +197.342 |
| [TT 1.8 V 25 °C](tt624.json) | 624 / 303 / −135 | `n+3` | 1603 | [2623.5–2891.5](tt624-pins.json) | 2656 | +76.462 / +8.241 |
| [SS 1.4 V −40 °C](ss3290.json) | 3290 / 1400 / −1060 | `n+2` | 304 | [9361–11205](ss3290-pins.json) | 10350 | +334.971 / +708.582 |

Only TT achieved [complete overlap](../routed_pvt/run.py). At each of
eight handoffs, all 256 new input pairs rose at least 130.943 ps before
the first previous receiver pulse. At FF and SS these rises followed the
first previous receiver pulse and preceded the last. Throughout the new
input rise interval, 90–96 arithmetic gates at FF and 56–60 at SS still
held the previous word high.

The [interrupted FF run](ff595-partial.json) exited with status 143
after 2978.5 ps. The complete run reproduced the same deck and all 1,094
complete samples byte for byte. The fastest connected DFF clock slew was
10.108 ps, only 0.108 ps above the Liberty table floor.

## Nine-word TT stress test

The [transfer burst](tt624-stress.json) uses the [nine TT vectors](../readout/REGISTERED.md#check-the-reset-failure-at-624-ps)
with period, phase, loads and capture settings unchanged. All 360 bits
were correct at 2636, 2656 and 2676 ps after launch. The [measured pins](tt624-stress-pins.json)
give 70.225 ps of guarded setup margin and 3.221 ps of hold margin.

The [reset samples](tt624-stress-guards.json) show 18 gaps on four
arithmetic rail pairs and 36 gaps on eight input pairs where the rails
never both fell below 0.18 V at a sample. Before pulse 7, counting from
zero, the lowest joint sample was 0.41381 V at pair 379 and 0.41438 V
at its gate input `pin_xg409_cf`. The extra clock loads leave the
original TT reset failure in place. FF and SS cover only the shorter
burst.

## Why add eight loads?

In the [clock probe](probes.json), the FF 435 ps setting left eight single-sink
DFF clock pins faster than the 10 ps Liberty table floor. The fastest fall at
`pin_xout26_clk` took 8.694 ps from 80% to 20% of 1.95 V. This leaves the
constraint unverified. It does not establish a capture failure.

The `--spares` variant connects one `clkinv_2` input directly to each of
those eight pins, bits 6 and 9 of each sum. The inverter outputs have
no external loads. ngspice uses the cell transistors. The [HD Liberty
tables](tables.json) give input capacitances of 5.142 fF at FF, 5.174 fF at
TT and 4.444 fF at SS. The [cell dimensions](../area/hd.json) add 40.0384 µm²
to 57,845.4784 µm² of cell area. The total is 57,885.5168 µm². The added
loads have no placement or wire extraction.

Compared with the [original TT burst](../readout/registered-tile.json),
the extra loads moved the start of the common Q interval 10 ps later.
Its end moved 5 ps later. The fixed read and 8.241 ps worst hold margin
were unchanged. The integrated supply energy for the full nine clocks
increased from 2534.313 to 2536.238 pJ.

The clock probe retains the clock paths, SR latches and DFFs. It holds
the absent arithmetic outputs low. The separate [launch probe](../readout/probe.py)
drives zero, all ones and zero through the input bank and transmitters.
Both probes ground coupling to omitted nets. Only the connected tile tests
pulse propagation and capture under switching activity.

| Clock probe | Period / high (ps) | Slew range (ps) | Guarded high / low slack (ps) |
| --- | ---: | ---: | ---: |
| FF, original | 435 / 205 | 8.694–11.757 | Outside table on 8 pins |
| FF, eight loads | 435 / 205 | 10.177–14.903 | +108.657 / +81.124 |
| TT, eight loads | 624 / 303 | 15.089–21.733 | +95.472 / +48.487 |
| SS, original | 2190 / 990 | 32.261–55.293 | +143.136 / −197.133 |
| SS, eight loads | 3290 / 1400 | 35.405–72.930 | +535.425 / +484.504 |

The FF launch probe at −100 ps phase had 8.512 ps of transmitter trail
margin. A three-edge capture at 435 ps risks overwriting the result.
The [standalone FF dot](../compact_rc/evidence/tight460_ff.json) leaves
its common 10/90% band at 1319.5 ps, or 859.5 ps into the next word.
Adding the measured 130 ps spine delay and subtracting two 435 ps periods,
155 ps of capture clock delay and 38 ps of hold budget gives about −74 ps.
This estimate uses another layout to choose a test point. The tile checks
the actual D pin at each local clock edge.

At SS, 2190 ps with data centered 545 ps before each edge missed the
transmitter lead requirement by 326.427 ps. At 3290 ps with data centered
1060 ps early, the launch probe had 219.926 ps of lead margin and
387.217 ps of latch setup margin. The first root edge moved from 200 to
1200 ps to provide a full setup interval after startup. In the connected
run, all 40 local clear pins fell below 10% by 176.138 ps. The first
receiver pulse reached half supply at 5377.916 ps.

## Check the registered interface

The [full checker](tile.py) uses the [TT stimulus and reset](../readout/REGISTERED.md).
It checks driver pulses, every gate input, receiver rails, latch and
transmitter pins, sampled DFF inputs, registered output ports and the quiet
tail. The two-edge tests also check the extra repeated capture.
Each fixed read needs 20 ps of common output stability on each side.
The testbench supplies the root clock and external data with ideal sources.
The circuit includes no phase generator or corner selection.
The maximum ngspice steps are 3 ps at FF, 5 ps at TT and 14 ps at SS.

The [constraint reader](limits.py) checks both data polarities for setup and
hold, the low phase of `dlxtn_1` and both phases of `dfxtp_1`. It bounds the
Liberty tables from 10 ps to the observed 20–80% slew rounded up to 5 ps.
Each clock probe uses the leading edge of each phase at each leaf. The
connected bank uses the largest slew over all capture clocks. Slews outside
the first interpolation rectangle block a pass. The D and Q checks use
sampled 10/90% intervals. Saved pin-event voltages use the TT checker’s
1.8 V scale. Pulse extrema and energy use the actual supply.

With period `T` in ps, the [interval allowance](../sync/check.py) is
`ceil(5 + T/1000)` ps, or `ceil(5 + T/2000)` for each pulse width.
The checker clamps negative Liberty constraints to zero, adds 20 ps of
uncertainty and charges one interval for latch setup, latch hold and
transmitter trail. Transmitter lead requires 20 ps. Capture at edge
`n+k` charges `k+1` intervals for setup and `k` for hold.

## Reproduce

From `wave-physical`, run the offline tests with Python 3.10+ and the
sibling [transfer vectors](../../../wave-eda/surfing/transfer/routed/guide640_extremes_plan.json). Set
[`SKY130HD`](../../README.md#map-and-time-the-designs) to repeat extraction
from the three pinned Liberty libraries as part of the tests.

```sh
python3 -B -m unittest surfing.registered_pvt.test_registered_pvt
```

For ngspice, prepare the [registered route](../registered_route/README.md)
at `build/surfing/registered_route/tile_reg` and the [model cache](../README.md#reproduce).
Use a fresh directory for each run. The arguments after the probe type
and corner specify the period, high time, signed data phase in ps and
work directory.

```sh
work=$(mktemp -d)
nice -n 15 python3 -B -m surfing.registered_pvt.run clock ff 435 205 -100 "$work/clock" --spares --simulate
nice -n 15 python3 -B -m surfing.registered_pvt.run launch ss 3290 1400 -1060 "$work/launch" --rise 1200 --simulate
nice -n 15 python3 -B -m surfing.registered_pvt.run tile ff 595 255 -130 "$work/ff" --cycles 2 --spares --simulate
nice -n 15 python3 -B -m surfing.registered_pvt.run tile tt 624 303 -135 "$work/tt" --spares --simulate
nice -n 15 python3 -B -m surfing.registered_pvt.run tile ss 3290 1400 -1060 "$work/ss" --rise 1200 --cycles 2 --spares --simulate
```

Omit `--simulate` to remeasure a retained `trace.raw`. Inspect `pvt.json`
and the full tile’s `pvt-pins.json`. A failed check returns 1. Repeating
the FF clock probe without `--spares` reproduces the missing slew coverage.
Repeat the TT command with `--stress` and a fresh directory to reproduce
the reset failure and write `pvt-guards.json`.
