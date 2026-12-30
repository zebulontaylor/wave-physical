# Drive the routed clock from a SKY130 HD input

The [transient bench](drive.py) connects a `clkinv_2` and a `bufinv_16`
between a single ideal clock generator and the [registered block](../registered_route/README.md).
Both cells invert. The two together preserve polarity. The generator
uses 80 ps linear edges and drives a nominal 7.174 fF, including 2 fF
of wire. The added cells occupy 35.0336 µm². At TT the intermediate
load is 8.784 fF and the final load is 85.5893 fF for the dot or
216.841 fF for the tile. These loads include Liberty pin capacitance
and count coupling once. The full transient uses the
[HD transistor models](../reference/hd.py) and both terminals of each
extracted coupling capacitor.

## Read all ten dot outputs at a fixed time

The [driven dot](dot.json) returned all 60 expected bits at 640 ps,
1.8 V and 25 °C. Six consecutive words include a repeat. Three extra
clocks drain the registered interface. The generator supplies 329 ps
high and 311 ps low. A fixed 211 ps insertion budget shifts the 80 ps
data transitions from −135 ps to +76 ps relative to the generator.
The checker reads the whole output at 2931 ps after launch, including
that same 211 ps. Across the six words the common stable interval
was 2866.5–3163.5 ps. No offset tracks the measured edges.

| Clock measurement | Delay from generator (ps) | Maximum skew (ps) | Minimum high / low (ps) |
| --- | ---: | ---: | ---: |
| Driven port | 210.933–211.542 | 0 | 305.884 / 333.526 |
| Eight first buffer pins | 211.398–213.976 | 1.978 | 305.803 / 333.540 |
| 32 latch gates | 337.779–340.737 | 1.721 | 307.129 / 331.890 |
| Capture bits 0–6 | 430.193–437.619 | 6.304 | 297.549 / 340.414 |
| Capture bits 7–9 | 609.213–612.310 | 1.800 | 308.172 / 330.734 |

Port rise and fall slew reached 61.970 and 35.219 ps. The [capture
pins](dot-pins.json) use staggered clocks derived from generator edge
`n+3`. Their separation across both groups reached 180.909 ps.
At any given capture pin successive rising edges were
639.460–641.189 ps apart.
The guarded flop setup and hold margins were 113.755 and 6.146 ps.
The latter is close to the 5 ps maximum transient step. Latch setup
and hold margins were 34.979 and 315.594 ps. The transmitter data
led and trailed the 10% launch pulses by 34.635 and 13.054 ps beyond
the guards. The [registered checks](../readout/REGISTERED.md) covered
2,754 driver pulses and 4,806 gate input pairs. The final 313.5 ps
were quiet.

The 15,217.0944 µm² routed dot plus the upstream pair totals
15,252.1280 µm² in cells. Integrating current from the common 1.8 V
supply over 7980 ps gave 644.557 pJ, including 5.207 pJ measured
through a zero-volt sense branch feeding the added pair. The total
excludes work supplied by the ideal input sources. Changing source
duty and slew also changes internal switching energy. Subtracting
the ideal-clock baseline would not isolate the driver cost.

## Where the physical model begins

The added driver pair has no placement. Each of its first two links
uses 20 Ω with 1 fF at each end. The feeder from the last driver to
the existing internal met3 port uses 40 Ω with 2 fF at each end.
These are trial loads. The [extracted signal wires](../readout/REGISTERED.md)
begin at that port. Placing the driver away from the port would change
the load, delay and duty measured here. An optional longer feeder uses
160 Ω and 16 fF total. The clock generator, phase control, data sources
and supply remain ideal.

In the deck, `clk` is the generator reference and `port_clk` is the
driven block port. All timing uses the generator's 50% rising crossings
at `200 + nT` ps for period `T`. `driver.clocks.port` measures the block port and
`interface.port` measures the source. Skew is the difference between
the latest and earliest rising edge among the specified pins on the
same cycle. High and low widths use 50% crossings. Slews use 20–80%.
The checker requires a complete sequence at 10%, 50% and 90% of 1.8 V.

The TT Liberty output load limits are 395.518 fF for `clkinv_2`,
1509.714 fF for `bufinv_16` and 517.283 fF for `clkbuf_4`. The
smallest applicable transition limit for those cells is 1498.258 ps.
Meeting those limits alone does not guarantee complete pulses at
640 ps. A single `clkbuf_4` driving the dot reaches just
1.459–1.471 V across three pulses, below the required 1.62 V.

## Screen the first clock stages

The [eight three-clock screens](screens.json) include the true
resistors and capacitors on the primary net and the outputs of every
first `clkbuf_4`. Coupling to omitted neighbors sees ground. The first
buffers use transistors. Their loads use 1.745 fF per `dlxtn_1/GATE_N`
and 10.218 fF per `clkinv_4/A`. The maximum step is 2 ps. A passing
screen requires complete clock crossings and electrical limits. It
makes no arithmetic, launch or capture decision.

| Block | Final stage | Generator high (ps) | Driven port high (ps) | Maximum rise / fall slew (ps) | Added driver energy (pJ) |
| --- | --- | ---: | ---: | ---: | ---: |
| Dot | Weak `clkbuf_4` alone | 303 | 250.096–254.360 | 210.999 / 167.937 | 0.779 |
| Dot | One `bufinv_16` | 303 | 280.370–280.375 | 61.373 / 34.670 | 1.722 |
| Dot | One `bufinv_16` | 329 | 306.233–306.255 | 61.373 / 34.725 | 1.718 |
| Dot | Same, 16 fF feeder | 329 | 304.042–304.051 | 74.860 / 42.854 | 1.834 |
| Tile | One `bufinv_16` | 303 | 248.831–250.867 | 143.674 / 67.383 | 2.818 |
| Tile | One `bufinv_16` | 370 | 311.976–321.650 | 143.969 / 64.574 | 2.922 |
| Tile | Three `bufinv_16` | 303 | 276.644–276.662 | 61.019 / 35.326 | 4.588 |
| Tile | Three `bufinv_16` | 329 | 302.663–302.737 | 61.030 / 35.365 | 4.565 |

The tile has 162.297 fF of clock wire and 24 first-stage inputs.
Three identical parallel outputs share one `clkinv_2` predriver and
use 95.0912 µm² in total. At 329 ps generator high they reduce the
driven port's delay range to 249.171–249.246 ps. Skew at the 24
first-stage inputs still reaches 17.625 ps. The parallel case assumes
identical input and output nodes on all three drivers. Unequal wiring
and current sharing remain untested.

## Clock the tile boundary

The [640 ps tile test](tile-boundary.json) retains 532 cells on the registered
route plus one driver pair. It connects all 64 input latches, 128
transmitters, their launch trees, the capture clocks and 40 output
flops. The data sources apply zero, all ones and zero, changing
161 ps after the generator edge. This uses the 304 ps delay estimate
through the driver and first buffer relative to direct clock drive,
then applies the −143 ps data offset. The 304 ps budget includes the
effect of changed slew on the first buffer. The port itself rises
earlier. The circuit is a launch and clock check. It grounds the 40
SR output nodes in place of the arithmetic and grounds coupling to
omitted nets. It cannot establish D setup, hold or a correct tile result.

At 370 ps high and 270 ps low the driver used 2.924 pJ across three
clocks. At the port, high time measured 313.221–321.237 ps and
rise/fall slew reached 148.092/66.442 ps. The 24 first-stage pins
saw up to 18.603 ps of skew. The 64 latch gates closed within 3.643 ps
of one another. The two capture groups spanned 8.200 and 9.011 ps.
The smallest transmitter lead and trail margins were 22.712 and
20.869 ps. The capture clock pulse widths cleared their high and low
guards by 82.764 and 79.157 ps.

The generator repeats every 640 ps. On startup a capture pin took
649.851 ps between its first two rising edges, longer than the nominal
period by 9.851 ps. This exceeds the 6 ps per-interval scale in the
[readout guards](../readout/README.md#timing-checks). The observed
interval includes the modeled circuit response. The guards allow
additional uncertainty. At [336 ps high](tile-short.json), the largest
capture interval fell to 646.000 ps. The minimum high pulse at the
timing spine also narrowed from 302.749 to 271.704 ps. The transmitter
lead and trail margins were 18.300 and 36.174 ps. These two settings
trade a smaller interval change for shorter timing pulses.

At [624 ps](tile-624.json), the source runs 360 ps high and 264 ps
low. Data changes 169 ps after its rising edge. The same two cells
used 2.931 pJ over three clocks and delivered 302.318–310.975 ps high
at the port. The 64 latch gates saw up to 3.636 ps of skew. The early
and late capture groups saw 8.256 and 8.594 ps. The longest observed
interval on one capture pin reached 634.527 ps during startup.
Transmitter lead and trail margins measured 17.981 and 18.083 ps.
Capture clock high and low margins measured 71.821 and 73.580 ps.

## Compare the tile with direct clock drive

The [direct 640 ps check](../readout/registered-tile-640.json) on
`tile_reg` missed the hold budget by 19.632 ps with 303 ps high and
−143 ps data phase. Capture uses edge `n+3`. Increasing the period
delays that edge relative to the next word, so a longer period can
reduce hold margin. The [direct 624 ps check](../readout/registered-tile.json)
kept the 303 ps high time and used −135 ps phase. Setup and hold
margins measured 76.463 and 8.241 ps, respectively. The 40-bit read
at 2656 ps fell within the shared 2613.5–2886.5 ps valid interval.

For the powered check the 304 ps insertion allowance moves both the
data and the read. Data changes at +169 ps and the common 40-bit read
is fixed at `4 × 624 + 160 + 304 = 2960` ps. The generator drives
360 ps high and 264 ps low. The transient includes all 1984 routed
cells and both upstream cells, 57,880.5120 µm² in total. Each of
the 40 output ports drives 6 fF.

In the [three-clock boundary screen](tile-624.json), the [per-pin
slew checks](tile-624-pins.json) found the tightest high pulse at
flop 12 and the tightest low pulse at flop 7. Their margins were
71.821 and 73.862 ps. The screen keeps the clock and I/O cells
and omits the arithmetic.

The [powered tile](tile.json) returned all 240 expected bits.
The six 40-bit words shared a 2923.5–3197.5 ps valid interval,
leaving at least 36.5 ps on either side of the read. At the
[local flop pins](tile-pins.json), setup and hold cleared the
170 and 38 ps budgets by 80.464 and 11.805 ps. The shortest hold
occurred at bit 30 on generator edge 5, counting from zero. The
smallest latch setup and hold margins were 27.636 and 343.378 ps.
The guarded transmitter lead and trail were 13.290 and 10.365 ps.

| Clock measurement | Delay from generator (ps) | Maximum skew (ps) | Minimum high / low (ps) |
| --- | ---: | ---: | ---: |
| Driven port | 256.960–265.488 | 0 | 302.169 / 318.530 |
| 24 first buffer pins | 257.235–283.896 | 18.362 | 300.635 / 318.543 |
| 64 latch gates | 422.731–436.122 | 3.631 | 293.321 / 324.375 |
| 28 early capture flops | 522.585–540.493 | 8.329 | 287.169 / 330.196 |
| 12 late capture flops | 704.469–723.304 | 8.593 | 292.636 / 320.562 |

Port rise and fall slew reached 148.129 and 67.241 ps. At a single
flop, rising edges were 623.513–634.509 ps apart, including startup.
Across both groups the same-edge capture skew reached 191.219 ps.
The shortest high and low pulses cleared their guards by 78.169 and
73.562 ps. All 11,016 driver pulses arrived in order. The lowest peak
was 1.64104 V at `f354`. The highest between-pulse minimum was
0.11940 V at `pin_xg863_bf`. The final 172.5 ps were quiet.

Over 7792 ps the supply delivered 2505.865 pJ, including 8.866 pJ
through the driver pair. This covers nine clocks including drain.
The result applies to the stated six words, modeled feeder, ideal
power grid and TT devices.

## Challenge the clock setting

Keep the same route, driver, duty, data phase and simultaneous read
while changing the inputs. With `--full --stress` the driver bench
uses the [nine transfer vectors](../../../wave-eda/surfing/transfer/routed/guide640_extremes_plan.json)
and three drain clocks. This gives a separate test of the same clock
network under different switching activity.

A [directed carry test](carry.json) forced opposing transitions in all four sums.
After the zero and all-ones launches, apply these four packed words
in order. The [tile reference](../../../wave-array/surfing/graph.py)
puts the two rows in the low half and packs the result in 10-bit
fields, starting with the low field.

| Packed operands (hex) | Four unsigned sums |
| --- | --- |
| `0def0dfe07fe07ef` | 511, 512, 512, 511 |
| `0def0dfe07ef07fe` | 512, 511, 511, 512 |
| `0dfe0def07ef07fe` | 511, 512, 512, 511 |
| `0dfe0def07fe07ef` | 512, 511, 511, 512 |

Changing a row pair, then a column pair, then a row pair toggled
all 40 result bits on three consecutive transitions. All
[240 registered bits](carry-pins.json) matched at the original
2960 ps read. Setup and hold cleared their guards by 77.511 and
11.734 ps. The weakest timing pulse reached 1.62064 V, only
0.64 mV above the threshold.

**The carry burst failed reset.** Between launches 1 and 2, counting
from zero, the active `t815` pulses crossed half supply on the way
down at 2377.167 ps and on the way up at 2536.977 ps. At 2454.5 ps,
the lowest sampled maximum over both rails was 0.20766 V at gate 815,
0.20614 V at `xg863` input B and 0.20609 V at `xg864` input B. All
three needed to fall below 0.180 V. The positive six-word case does
not qualify this setting for arbitrary operands. The [direct-clock
transfer test](../readout/registered-tile-stress.json) also exposed
an incomplete reset on a different burst.

The driver bench is TT at 1.80 V and 25 °C. A corner comparison needs
the selected transistor models for the upstream pair, HD boundary,
arithmetic and pulse network together. Set thresholds as fractions of
the actual supply and rebuild the latch and flop constraint tables
from each corner's Liberty. Test the fixed timing first at FF
(1.95 V, −40 °C) and SS (1.40 V, −40 °C), then characterize tuned
settings separately. The [unregistered corner tests](../routed_pvt/README.md)
also motivate checking power-up and the reset pulse before counting
valid words. Model the feeder from its placement before attributing
a margin to the physical clock path.

## Reproduce

Run from `wave-physical` with Python 3.10+ and the sibling checkouts.
The offline check uses the saved route, measurements, register events
and timing tables. To check pin loads, areas and limits against the
three pinned libraries, set [`SKY130HD`](../../README.md#map-and-time-the-designs)
and add `--liberty "$SKY130HD"` to the first command.

```sh
python3 -B surfing/root_drive/verify.py
python3 -B -m unittest surfing.root_drive.test_drive
```

Live simulations require the [ngspice setup](../README.md#reproduce)
and both [registered routes](../registered_route/README.md). Run
one command at a time in a fresh work directory. The screen command
expects the weak driver to fail. Running that case alone with
`drive.py` and `--count 0` writes its diagnostics and returns 1.

```sh
suite=surfing/root_drive
route=build/surfing/registered_route
work=$(mktemp -d)
nice -n 12 python3 -B "$suite/screens.py" "$work/fanout" --simulate
nice -n 12 python3 -B "$suite/drive.py" "$route/dot4_reg" "$work/dot" \
  --full --high 329 --insertion 211 --phase=-135 --simulate
nice -n 12 python3 -B "$suite/drive.py" "$route/tile_reg" "$work/boundary" \
  --boundary --high 370 --insertion 304 --phase=-143 --simulate
nice -n 12 python3 -B "$suite/drive.py" "$route/tile_reg" "$work/short" \
  --boundary --high 336 --insertion 304 --phase=-143 --simulate
nice -n 12 python3 -B "$suite/drive.py" "$route/tile_reg" "$work/tile624" \
  --boundary --period 624 --high 360 --insertion 304 --phase=-135 --simulate
nice -n 12 python3 -B "$suite/drive.py" "$route/tile_reg" "$work/full624" \
  --full --period 624 --high 360 --insertion 304 --phase=-135 --simulate
# Expected to exit 1 with one driver and two input reset failures.
nice -n 12 python3 -B "$suite/drive.py" "$route/tile_reg" "$work/carry624" \
  --full --carry --period 624 --high 360 --insertion 304 --phase=-135 --simulate
```

Each simulation writes `run.sp`, `run.log`, `trace.raw` and `results.json`.
The full bench also saves `pins.json`. Omit `--simulate` to remeasure
the same trace with the same parameters. The full tile command checks
six useful words and three drain clocks.

To remeasure the 624 ps boundary with a separate slew budget for
each flop, preserve the aggregate report before replacing it.

```sh
cp "$work/tile624/results.json" "$work/tile624/aggregate.json"
python3 -B -m surfing.root_drive.corners "$route/tile_reg" "$work/tile624" tt 624 360 304 -135
```
