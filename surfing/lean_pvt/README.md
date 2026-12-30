# Timing the inset tile across corners

Both [cut2](../compact/design.py) and [tail3](../lean/relays.py) keep two complete
words in flight at TT, FF and SS in six-launch bursts. The layout of the data
cells and the timing chain sizes are fixed across corners. The testbench
sets the period, data phase and read delay separately for each corner.

One root drives four 12-tap spines. The [inset data cells](../dense/inset.spice)
include device geometry and internal capacitances. The timing network and
interfaces use schematic devices, with modeled timing-tree wires and lumped
rail loads. Each six-launch burst sends five distinct 64-bit words and repeats
the last one. The reported read uses one delay from each launch for all
40 asynchronous receiver outputs.

## Complete words in flight

Both tables use [0.95 µm post-launch inverters](../trim/chain.py). All
times are in ps. The data ramp center and read delay are relative to
the launch root. The common window is the interval when every
receiver holds its expected value across all launches. Lead is the
earliest old result rise minus the latest new input rise, minimized
over the five launch boundaries. A positive lead puts two complete words in flight.

| cut2 | Period | Data | Read | Common window | Guard before / after | Lead |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [TT, 1.80 V, 25 °C](traces/tt_w095.json) | 520 | 70 | 1,510 | 1,432.5–1,552.5 | 77.5 / 42.5 | 100.097 |
| [FF, 1.95 V, −40 °C](traces/ff_w095.json) | 330 | 40 | 950 | 892.5–988.5 | 57.5 / 38.5 | 68.472 |
| [SS, 1.40 V, −40 °C](traces/ss1800_w095.json) | 1,800 | 120 | 4,700 | 4,528–4,900 | 172 / 200 | 93.203 |
| [SS, longer period](traces/ss_w095.json) | 2,040 | 120 | 4,800 | 4,524–5,136 | 276 / 336 | −148.909 |

All 240 stored bits pass at each selected read. Sampling at exactly three
periods finds four unsettled bits at both TT and FF. At SS with 1,800 ps
spacing it finds 33 wrong and 14 unsettled bits. The new input rails
arrive before any old result there, but some new partial products arrive
as much as 176.694 ps after the first old result.

At SS the 2,040 ps burst has at least 155 arithmetic gates still high
throughout the next input rise span. The last old result arrives at least
723.569 ps later, but the first old result has already appeared. This
longer period fails the
[two-word test](../../../wave-lab/reports/surfing/check/decode.py).

## A fixed 1,520 ps read at TT

At 1.80 V, 520 ps spacing and a +70 ps input phase, raising the
temperature to 100 °C shifted the start of the cut2
receiver window by 60 ps. All bits were correct at the nominal 1,510 ps
read, but the hot waveform left only 17.5 ps before sampling. Moving
the read 10 ps later met the 20 ps guard across four experiments.

| Experiment | Launches | Common window (ps) | Guard at 1,520 ps | Lead (ps) |
| --- | ---: | ---: | ---: | ---: |
| [Nominal at 25 °C](traces/tt_w095.json) | 6 | 1,432.5–1,552.5 | 87.5 / 32.5 | 100.097 |
| [100 °C](traces/tt100.json) | 6 | 1,492.5–1,592.5 | 27.5 / 72.5 | 121.609 |
| [±25 mV row threshold split at 25 °C](../lean_ocv/tt_w095.json) | 6 | 1,452.5–1,552.5 | 67.5 / 32.5 | 98.900 |
| [Eight-word sequence at 25 °C](../../../wave-eda/surfing/inset/trim520_witness.json) | 8 | 1,477.5–1,552.5 | 42.5 / 32.5 | 97.225 |

The [shared interval](intersection.json) runs from 1,492.5 to 1,552.5 ps.
Reserving 20 ps on each side leaves **1,512.5–1,532.5 ps**. The
temperature, threshold and sequence changes were tested separately.
This interval applies to the measured bursts. A phase generator or
sampling flop would have to fit its own uncertainty inside the margins.

### The same sensor code fails on opposite sides of 1.80 V

At TT, 1.75 V and 25 °C, two [isolated timing probes](../../../wave-lab/reports/surfing/presets/probe.json)
both measured a final tap delay of 1,004.749 ps and a pulse width of
236.109 ps. The [decoder](../../../wave-lab/reports/surfing/presets/probe.py)
selected code 2 before the tile run. This kept the 520 ps period, +70 ps
data phase and 1,520 ps read. The [tile](traces/tt175.json) passed all
6,192 timing leaf pulses and the last new input led the first old result
by at least 130.056 ps. All 240 bits were correct, but the read left
only **7.5 ps before sampling** and 82.5 ps after. Even interpolating the
90% crossing of `q18` at 3,787.787 ps gives just 12.213 ps before the
fifth read at 3,800 ps.

At [1.85 V](traces/tt185.json) the probe measured 918.197 ps delay and
216.421 ps width and selected code 2 again. All 6,192 timing leaf pulses
passed, and the input lead was at least 73.537 ps. This time the next
word reached the receivers too early. The third read at 2,760 ps found
all four least significant bits (`q0`, `q10`, `q20`, `q30`) unsettled.

| Supply at 25 °C | Sampled window (ps) | With 20 ps guards (ps) | Read at 3 periods (1,560 ps) |
| --- | ---: | ---: | --- |
| 1.75 V | 1,512.5–1,602.5 | 1,532.5–1,582.5 | 47.5 / 42.5 ps guard |
| 1.80 V | 1,432.5–1,552.5 | 1,452.5–1,532.5 | 4 unsettled bits |
| 1.85 V | 1,367.5–1,507.5 | 1,387.5–1,487.5 | 2 wrong, 19 unsettled bits |

**No guarded read covers all three voltages.** Interpolating the 90%
crossings gives an upper bound on the shared interval independent of
how the checks round to the sample grid. At 1.75 V, `q18` settles
1,507.787 ps after launch. At 1.85 V, `q10` leaves its high level at
1,511.529 ps. This leaves at most 3.742 ps for both 20 ps guards.

## Delaying the first three bits

[Restoring 16 relays](../lean/relays.py) delays bits 0–2 of each result.
All 256 new partial products then arrive before any old result bit at
every tested corner. The last column uses the latest product rise in
place of the latest input rise. The TT trace comes from the
[lean tile experiments](../lean/traces/).

| tail3 | Period | Data | Read | Common window | Guard before / after | Lead | Product lead |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [TT](../lean/traces/tail3_w095_inset_gds_tt_480_d70_s100.json) | 480 | 70 | 1,540 | 1,437.5–1,582.5 | 102.5 / 42.5 | 209.251 | 129.229 |
| [FF](traces/ff330_tail3_w095.json) | 330 | 40 | 970 | 895.5–1,021.5 | 74.5 / 51.5 | 102.065 | 52.239 |
| [SS](traces/ss1800_tail3_w095.json) | 1,800 | 120 | 4,800 | 4,528–5,250 | 272 / 450 | 418.221 | 148.324 |

The [offline test](test_pvt.py) compares the 7,888 instance and load
lines across all three tail3 decks. At FF a three-period read at 990 ps
also passes with 94.5 ps before and 31.5 ps after. At TT the
[1,500 ps read](../lean/traces/tail3_w095_inset_gds_tt_480_d70_s60.json)
passes this burst but leaves just 5 ps before the read on the separate
[eight-word sequence](../../../wave-eda/surfing/inset/tail480_witness.json).
Reading at 1,540 ps leaves 45 ps before and 47.5 ps after on that sequence.

## Cell area and operating points

The fixed-width cut2 runs use the same 7,793 instance, resistor and
capacitor lines, including 96 timing inverters with 0.95 µm NMOS width
after the two launch pairs. The [0.95 µm](../layout/support.lef) and
[1.15 µm](../layout/taper.lef) inverters each occupy 1.84 × 5.44 µm. The
[inset area estimate](../area/dense.json) stays at 51,809.69 µm² before the
boundary allowance and 54,030.57 µm² including 104 flops and 15 clock cells.
The tail3 estimate is 54,430.95 µm² with the same allowance, up 400.38 µm².
The transistor decks use held voltage sources and asynchronous receivers.
They exclude physical boundary flops, clock selection and inter-cell routing.

At 520, 330 and 1,800 ps, equal throughput per area with the
[routed two-stage pipeline](../../pareto/route/pipe2d.json) would allow
50,365 / 50,147 / 62,915 µm² at TT / FF / SS, respectively. These budgets
use [1 ps static limits including the clock source](../../../wave-lab/reports/pareto/results.json)
of 2,385 / 1,507 / 10,313 ps, multiplied by the pipeline's 10,981 µm² and
divided by the corresponding launch spacing.
The TT budget at 480 ps is 54,562 µm², just 131 µm² above tail3.
These estimates exclude the cost of generating the corner-specific clocks
and phases.

## What counts as a passing burst

Each of the 1,224 cut2 dual-rail pairs must encode exactly six correct pulses.
The active rail must reach 90% of supply and both rails must return below
10% together between events. Each 30 ps input ramp must fit between the
neighboring 10% crossings at its transmitter. The receiver checks every
10%, 50% and 90% transition and requires at least 20 ps on both sides of
the chosen read. The root, 48 spine taps and 1,032 leaves must each reach
90% and reset below 10% between pulses. The same checks cover 1,240
dual-rail pairs and 1,048 timing leaves in tail3.

In the [304 ps FF control with 1.15 µm inverters](traces/ff.json) a read
at 912 ps fits in the common interval from 886.5 to 949.5 ps. Yet 660
of 6,192 timing leaf pulses missed 90% of the 1.95 V supply. The worst
reached 1.7224 V on `f991` on launch 3 (counting from zero). The crossing
counts use unrounded samples.

## Why a longer period missed bit 7

In the single-dot probes the second launch sums four copies of `15 × 15`.
Bit 7 in the expected sum of 900 depends on a late carry through gates 262,
275 and 288. At 1.40 V and −40 °C the carry arrives close to the
end of gate 301's assist pulse. The table uses picoseconds from this launch.
The peak is measured on the true output rail during the half-period following
the last enabling input, even if the pulse never crosses half supply.

| Probe | Assist at gate 301 | Carry arrives | Overlap | Peak | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| [1,700 ps, 1.15 µm](traces/dot_ss.json) | 2864–3614 | 3502 | 112 | 0.760 V | Misses 90% |
| [2,040 ps, 1.15 µm](traces/dot_ss2040.json) | 2862–3607 | 3515 | 92 | 0.635 V | Misses 50% |
| [2,040 ps, 0.85 µm](traces/dot_ss_w085.json) | 3142–3993 | 3404 | 589 | 1.496 V | Passes |

The first two probes center their 30 ps input ramps 180 and 120 ps after
each root respectively. Both clear the 10% launch guard. The last two use
identical sources. Reducing the width of both inverters in each pair after
the two launch pairs delays and widens the assist pulse. That comparison
changes transistor sizes. The 0.85 µm case is a diagnostic with no priced
inverter drawing.

The [fast-corner dot](traces/dot_ff.json) passes the data checks at 330 ps
spacing, but its common settled interval ends at 975.3 ps. A 990 ps read
finds three unsettled samples of bit 0. Reading at 920 ps leaves at least
54.5 ps on both sides across the six launches.

## Reproduce

From `wave-physical`, run the offline tests or measure a new transistor burst.
Use [the simulator setup](../README.md) for the latter.

```sh
python3 -B -m unittest discover -s surfing/lean_pvt
python3 -B surfing/lean_pvt/run.py tt_w095 --simulate
python3 -B surfing/lean_pvt/run.py tt_w095
python3 -B surfing/lean_pvt/intersection.py
```

Replace `tt_w095` with `ff_w095` or `ss1800_w095` to run another corner.
Use `tt100` for the hot control. The intersection check uses archived
receiver samples from this checkout and the sibling `wave-eda` checkout.
With all four default build directories present, `intersection.py --raw`
also checks the transient hashes and rereads all 1,040 receiver samples.
For the two extended cases use `ff330_tail3_w095` or `ss1800_tail3_w095`.
Use the [lean archive driver](../lean/archive.py) for the TT tail3 trace.
The simulator needs a fresh directory, by default `build/surfing/lean_pvt/<case>`.
Use `--work` to choose another directory for both commands. Without `--simulate`
the runner verifies the staged deck and libraries and rereads `trace.raw`.
It writes `build/surfing/lean_pvt/<case>/measurements.json` and exits 1 for a
rejected case. The `accepted` field records pulse, launch and storage checks.
The tile command also requires `all_inputs_before_first_output`. The
`dot_ss`, `dot_ss2040`, `ff`, `ss_w095`, `tt175` and `tt185` controls exit 1. Use `--save`
to replace the corresponding archive only after a matching remeasurement.
