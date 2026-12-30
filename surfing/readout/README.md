# Capture the 480 ps tile with SKY130 flops

The [tile with 16 restored relays](tail3.json) returned **240 of 240
correct bits** and passed the launch, pulse and capture checks at
nominal TT. The 40 registered outputs were stable together from
**2067.5 to 2302.5 ps** after launch for all six words. A fixed read
at 2120 ps recovers the complete 2×2 result. The 54,891.3952 µm²
estimate including a clock reserve misses equal throughput per area
against the 2,385 ps routed reference by 0.60%.

The [experiment](connected.py) drives the input latches, timing spines
and 40 output flops from one ideal root at 25 °C, 1.8 V and a 480 ps
period. Each 64-bit word supplies sixteen 4-bit operands for four dot
products. Six words, including an immediate repeat, count toward the
burst. The 2.083 billion tiles/s launch rate excludes fill and drain.

| Check on `tail3_w095` | Measured limit (ps) | Budget (ps) | Margin (ps) |
| --- | ---: | ---: | ---: |
| Latch output hold after transmitter pulse | 30.131 | 26 | +4.131 |
| D setup in the 10/90% band | 201.622 | 179 | +22.622 |
| D hold in the 10/90% band | 58.195 | 38 | +20.195 |
| Clock high | 229.356 | 209 | +20.356 |
| Clock low | 249.007 | 247 | +2.007 |
| Clock slew, maximum | 18.984 | 20 | +1.016 |
| Data slew, maximum | 39.626 | 80 | +40.374 |

The [pin measurements](tail3-pins.json) place the first seven local
capture edges 212.675–213.781 ps after root `n+3` and the final
three 334.101–334.317 ps after it. Clock to Q measured
194.164–231.953 ps at 50%, with at most 294.813 ps from a local
edge until that bit settled in its 10/90% band.

The smallest margins are below the 5 ps simulation step. A [1 ps
receiver replay](precision.json) applies the 20 recorded rail voltages
of the first sum to its original SR latches, ten output flops and three
clock branches. It returns all 60 bits with 1.946 ps low-width and
1.550 ps clock-slew margins. Input crossings move at most 0.073 ps
under waveform compression. This tests the receiver calculation alone.
The arithmetic and the other three sums still use the 5 ps transient.

The [registered signal routes](REGISTERED.md) include the wiring to
the launch latches and capture flops. The routed 2×2 tile passed at
624 ps and missed the hold guard at 640 ps. The
[earlier routed cores](ROUTED.md) use lumped boundary loads and
include a separate input-driver experiment.

## Why the shortened paths missed timing

The [shortened tile](inset.json) returned **240 of 240 correct bits** at
2120 ps from launch. The 40 registered outputs were stable together from
2087.5 to 2162.5 ps across all six words. The nominal TT transient passed
the Liberty crossing checks and **failed the stricter 10/90% timing guard**.

| Check | Measured minimum (ps) | Budget (ps) | Margin (ps) |
| --- | ---: | ---: | ---: |
| D setup at 50% | 212.481 | 179 | +33.481 |
| D hold at 50% | 67.359 | 38 | +29.359 |
| D setup in the 10/90% band | 165.939 | 179 | −13.061 |
| D hold in the 10/90% band | 36.986 | 38 | −1.014 |
| Clock high | 227.930 | 209 | +18.930 |
| Clock low | 250.398 | 247 | +3.398 |

The [pin records](pins.json) show why moving the clock alone cannot
close the sampled guard on bit 9. For the fifth useful word its D pin
reaches its valid band at 3712.5 ps. The capture root rises at 3560 ps,
so the local clock needs at least 331.5 ps of delay to cover setup.
For the second word D leaves its band at 2482.5 ps. From the 2120 ps
capture root the clock can wait at most 324.5 ps to preserve hold.
The measured branch delay is 325.479–325.514 ps. Bit 8 has the largest
setup deficit. Bits 9 and 29 tie for the largest hold deficit.

## Compare the two capture networks

In the [shortened tile](../lean/traces/cut2_inset_gds_tt_480_d70.json),
some sums skip two relay stages. With 6 fF on each receiver latch, the
common read interval across all six words and 40 bits extends from
1467.5 to 1492.5 ps after launch. A 25 ps aperture cannot cover the
217 ps setup and hold budget below. Slowing the clock on alternate banks
would ease the clock width check, but the data would still change every
480 ps.

Both circuits use the [extracted inset cells](../dense/inset.spice)
and both output rails on every bit. Each [SR latch](../io/io.spice) now
drives the D input of one `dfxtp_1` in addition to its original 6 fF.
Each DFF output drives 6 fF. A pair of clock inverters preserves polarity.
The shortened tile (`cut2`) uses six branches per sum. Each load models wire
capacitance at the corresponding inverter output, in addition to its
transistor loads. These values tune the clock delays. They have no
extracted routes.

| Bits in one sum | `clkinv_4` stages | Loads in order (fF) | Delay after edge `n+3` (ps) |
| --- | ---: | --- | ---: |
| 0, 1 and 2, 3 in pairs | 2 each | 5, 2 | 74.600–74.621 |
| 4, 5 | 4 | 12, 12, 2, 2 | 181.695–181.730 |
| 6 | 4 | 12, 12, 2, 4 | 182.718–182.747 |
| 7, 9 | 8 | 11, 11, 2, 2, 2, 2, 2, 2 | 325.479–325.514 |
| 8 | 8 | 15, 15, 5, 5, 2, 2, 2, 4 | 354.387–354.454 |

The [second circuit](../lean/relays.py), `tail3_w095`, restores two
relays to bit 0 and one to each of bits 1 and 2 in every sum. In the four
timing spines, [96 narrower inverters](../trim/chain.py) use 0.95 µm
NMOS devices. The [receiver intervals](../lean/limits.json) suggest
grouping the low seven bits and the high three bits separately.

* Bits 0–3 and 4–6 each share a `clkbuf_4` with 5 fF of wire load.
* Bits 7–9 share six `clkinv_4` cells with 9, 9, 2, 2, 2 and 3 fF of wire load.
* Each of those three branches drives two inverter pairs. The first
  inverter of a pair drives 1 fF and the second inverter. The second
  drives two DFFs and 2 fF or one DFF and 3.4 fF.

## Launch and retire a burst

The [launch circuit](../compact/launch.py) uses the `lp1` configuration.
A 225 ps high pulse and 255 ps low gap share 80 ps linear transitions.
Eight `clkbuf_4` cells each clock eight transparent-low latches. Four
more drive the timing spines. The external data changes over 80 ps
centered 165 ps before each rising root edge.

The root source is ideal. TT Liberty `A` pin capacitances are 2.106 fF
per `clkbuf_4` and 10.218 fF per `clkinv_4`. Sharing the early clock
stages cuts the root load from 270.504 fF (12 buffers and 24 inverters)
to 82.992 fF (20 buffers and four inverters), before routing. A physical
source must still deliver the modeled slew, duty and phase to every load.

`clear` initializes the SR latches before any rail pulse. The first
three clocks fill the pipeline and initialize the unreset DFFs. Each
useful operand launched at root edge `n` reaches its assigned DFF on the
local edge derived from root `n+3`. Read the 40 Q pins together at
`n+4` plus 200 ps, or 2120 ps from launch. The local capture times
differ, so observing each bit at its own clock would not establish a
whole-word result. The checker intersects the sampled 10/90% bands of
all 40 Q pins after the last local capture. Three extra clocks repeat
the final operand, allowing the six useful results to retire. Those
three additional waves must propagate and return to zero too.

## Timing checks

For `tail3_w095`, the [tile checker](../tile/measure.py) verified
11,160 data pulses and 9,432 timing leaf pulses. During the five
useful handoffs, 215–232 older arithmetic gates stayed high throughout
the new input rise interval. The 360 receiver input pulses spanned
204.257–375.257 ps at half supply. All monitored pulse nodes stayed
below 10% for the last 777.5 ps. The supply delivered 1902.552 pJ
across the nine clocks and the quiet tail.

For `cut2`, the [launch check](../compact/launch.py) passed with a minimum margin
of 4.055 ps after a transmitter pulse. The [tile checker](../tile/measure.py)
verified 11,016 data pulses and 9,288 timing leaf pulses across nine
clocks. During the five useful handoffs, 215–236 older arithmetic gates
remained high throughout the new input rise interval. The last 837.5 ps
of the transient were quiet. The 360 receiver input pulses measured
102.619–345.916 ps wide at half supply.

The [TT constraints](../sync/limits.json) bound data slew at 80 ps and
single-bank clock slew at 20 ps, measured from 20% to 80% of supply.
For `cut2` the largest measured slews were 79.058 and 19.398 ps.
Allow 20 ps of uncertainty and 6 ps per clock interval. For capture
between three and four periods after launch, charge four interval errors
to setup and three to hold. That requires 135 + 20 + 24 = 179 ps of setup
and 0 + 20 + 18 = 38 ps of hold. The primary screen uses sampled 10/90%
stable intervals. The separate 50% crossing check uses the Liberty
thresholds. Each high and low phase must cover its own width requirement
plus 26 ps. The 5 ps transient step limits the precision of small
margins. The [HD transistor translation](../reference/hd.py) uses regular
360 nm NFETs for the special pass devices and approximates junction areas.

## Area at the boundary

The [inset cell estimates](../area/dense.json) include the receiver
latches. Replace the 104-flop allowance with the actual boundary cells
and include a separate 138.8832 µm² clock distribution reserve once.

| Item (µm²) | `cut2` | `tail3_w095` |
| --- | ---: | ---: |
| Pulse tile and balancing loads | 51,809.6896 | 52,210.0736 |
| 64 input latches | 960.9216 | 960.9216 |
| 12 input and spine clock buffers | 90.0864 | 90.0864 |
| 40 output DFFs | 800.7680 | 800.7680 |
| Capture clock buffers | 0 | 60.0576 |
| Capture clock inverters | 980.9408 | 630.6048 |
| Cells and modeled pads | 54,642.4064 | 54,752.5120 |
| Including distribution reserve | 54,781.2896 | 54,891.3952 |

The 16 extra relays increase area after pad changes by 400.3840 µm².
Sharing clock paths replaces 40 of the 112 clock inverters with eight
buffers, saving 290.2784 µm². For the 10,981 µm² `pipe2d` reference,
multiply its cell area by its period and divide by 480 ps to obtain
the equal-throughput-per-area budget.

| Reference period | Budget (µm²) | Budget minus `tail3_w095` (µm²) |
| --- | ---: | ---: |
| [2,400 ps on the 100 ps grid](../area/COMPACT.md#throughput-per-cell-area) | 54,905.0000 | +13.6048 |
| 2,385 ps on the finer grid | 54,561.8438 | −329.5515 |

The finer period comes from the routed control measurements in
`wave-lab/reports/surfing/MEASUREMENTS.md`. Both estimates exclude
delay trimming, extra clock
and data drivers, control, calibration and layout whitespace. The wire
loads are estimates. The supply energy includes all nine clocks and
the quiet tail but excludes the ideal clock and input sources. Neither
deck establishes a routed throughput or area advantage.

### Can a real buffer drive the root?

The [Liberty estimate](distribution.py) uses the same TT library as the
flop checks. At 48 ps input slew (20–80%), a single `clkbuf_16` driving
82.992 fF would give 102.110 ps rise and 71.777 ps fall slews. Both
exceed the simulated 48 ps. Splitting the load between four such cells
gives each five `clkbuf_4` pins and one `clkinv_4` pin, or 20.748 fF.
One upstream `clkbuf_16` drives their four inputs at 29.588 fF. These
five buffers would use 125.1200 µm² of the 138.8832 µm² reserve.

Bilinear interpolation of the two stages predicts 43.934 ps rise and
36.643 ps fall slews at the branches. The 264.265 ps rise delay and
302.240 ps fall delay would stretch a 187.025 ps high pulse to 225 ps.
This calculation uses nominal pin capacitances and zero wire load.
It leaves source phase, pulse generation, skew and wiring unresolved.
The transistor deck starts at the ideal root after these hypothetical
drivers, so it excludes their delay and energy.

## Compare ordinary and alternating receivers

The [shared-transmitter tile](../optimized/rates/README.md) has a
different arithmetic graph. Its six measured words supply the
[80 rail waveforms](fanout.json) for two isolated receiver tests.
The [adapter](replay.py) rounds time to fs and voltage to mV and
removes points that interpolate within 2 mV of the rounded samples.
The 240 original rail pulses were 145.171–151.747 ps wide at half
supply. The maximum crossing shift in the piecewise linear source
is 0.048 ps. Replaying a voltage cannot feed new input capacitance
back into the arithmetic. The SR outputs still drive 6 fF plus the
actual DFF pins, and every DFF drives 6 fF.

| Loaded receiver | One bank | Two alternating banks |
| --- | ---: | ---: |
| Measured words | [6](one.json) | [6](two.json) |
| Registers | 40 | 80 |
| Ideal source transition after launch (ps) | Falling at 1680 | Rising at 1560 |
| Local rising capture after launch (ps) | 1704.848–1704.875 | 1710.018–1710.098 |
| Local high / low minima (ps) | 221.165 / 258.800 | 455.323 / 504.571 |
| Clock slew range (ps) | 17.411–17.812 | 75.013–104.966 |
| Setup / hold margin (ps) | 12.459 / 101.726 | 8.623 / 96.582 |
| Added flops and clock cells (µm²) | 975.9360 | 1661.5936 |

A train of 220 ps low pulses drives 20 `clkinv_4` cells, each driving
two flops and 4 fF. The alternating version uses two ideal 960 ps
sources 480 ps apart. Each drives four `clkbuf_4` cells with 450 ps
high pulses. Each buffer drives ten flops and 26 fF. The slower
clocks use the `tt_tree` limits, including 426 and 452 ps guarded high
and low widths. Both tests use 30 ps source edges and a 3 ps maximum
step. Every selected bank returns the expected 40-bit word 400 ps
after local capture. This excludes clock generation, phase delivery
and multiplexing the alternating outputs.

With a single DFF load the SR output has a common 10/90% interval
of 1513.400–1844.600 ps from launch. A DFF clock pin edge at 1560 ps
or 1680 ps would miss the guarded setup check. The measured clock
inverter supplies the extra delay in the single-bank test.

## Reproduce

From `wave-physical`, replay the stored readout evidence with Python 3.10+
and the sibling checkouts. The checker rebuilds each deck and checks
arithmetic, pulse widths, timing and cell counts. Inspect the original
samples or rerun the transients for analog measurements beyond the
saved pin crossings and summaries. A successful offline check reports
both bank replays, the shortened tile's capture failure, the restored
tile's passing margins, the 1 ps receiver replay and four dot tests.

```sh
python3 -B surfing/readout/verify.py
python3 -B -m unittest discover -s surfing/readout
```

To reproduce the upstream driver estimate, set `SKY130HD` to the
[Liberty directory](../../README.md#map-and-time-the-designs) and run
`python3 -B surfing/readout/distribution.py`.

Follow the [ngspice setup](../README.md#reproduce) and use new build
directories for fresh runs. The integrated command writes `run.sp`,
`run.log`, `trace.raw`, `pins.json` and `results.json`. Omit `--simulate`
to remeasure the completed transient. The recorded inset run exits 1
for the negative capture margin and leaves its measurements in place.

```sh
suite=surfing/readout
work=build/surfing/readout/local
nice -n 8 python3 -B "$suite/connected.py" "$work/tail3" --kind tail3_w095 --simulate
nice -n 8 python3 -B "$suite/precision.py" "$work/tail3" "$work/fine" --simulate
nice -n 8 python3 -B "$suite/connected.py" "$work/inset" --simulate
```

To repeat the two receiver-only tests, run each pair in order.

```sh
nice -n 8 python3 -B "$suite/replay.py" one 1680 "$work/one"
python3 -B "$suite/measure.py" one 1680 "$work/one"
nice -n 8 python3 -B "$suite/replay.py" two 1560 "$work/two"
python3 -B "$suite/measure.py" two 1560 "$work/two"
```

To rebuild the replay source, supply `--extract build/surfing/optimized/rates/tt/480ps`
and a new `--input` path to the first replay command. Use the same
`--input` path for the remaining commands. This requires the original
[480 ps transient](../optimized/rates/README.md#reproduce).
