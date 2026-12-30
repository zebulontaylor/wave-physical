# Generate a local clock burst from one CPU request

[`burst()`](generator.py) converts one accepted `slow_clk` edge into five
local clock pulses at `clk`. In the [DOT8 wrapper](../dot8/bench.py), the
first two pulses launch the low and high halves of a packed dot product.
Three more pulses retire the results through the same registered four-lane
datapath. The active-high `select` signal holds the upper operand through
drain. All local edges come from SKY130 HD transistors.

## Connect the generator

Insert the lines returned by `burst()` into a SPICE deck that supplies
`vdd`, ground `0`, [hd.spice](../reference/hd.py), [latch.spice](../compact/launch.py)
and the three input signals. Drive the following waveform at the controller
pins for the nominal TT test at 1.8 V and 25 °C. Times refer to 50% crossings.

* `slow_clk` has a 6,200 ps period, 380 ps high and 100 ps linear ramps.
* Start with `reset` high. Release it 600 ps before the first eligible edge
  or earlier. The reset signal clears the select latch directly. Keep reset
  low until the burst finishes. Asserting it mid-burst can drop select
  while the delay line continues issuing pulses.
* With 80 ps ramps, set `request` at least 350 ps before the rising edge
  and keep it until 100 ps after. A high level on consecutive edges
  launches consecutive bursts. A low level or active reset suppresses
  the whole burst.
* Connect `clk` to the [HD driver pair](../root_drive/README.md) and
  a second `clkinv_2` with 1 fF extra wire. The clock screen loads
  `select` with two `clkinv_2` inputs and 2 fF of wire. Each extra inverter
  drives 12 fF. Other loads require a new timing check.

A low-transparent latch stores the enable. The gate combines it with
the CPU clock and stretches the pulse with a delayed copy. Alternating
delay stages then produce overlapping pairs of taps. Each even tap
rises before the adjacent odd tap falls. The `a22oi_1` gates combine
these overlaps into individual pulses. A separate NAND latch uses
tap 1 to set select and tap 13 to clear it. Four delay stages beyond
the last pulse give the mux time to hold the high operand.

## Check the loaded clock

The [measurements](results.json) use the [registered DOT4 route](../registered_route/README.md).
The [bench](bench.py) keeps the two HD driver stages, the primary RC
network, eight `clkbuf_4` devices and their output RC networks.
The second-stage sinks use Liberty input capacitances. Coupling to
omitted nets sees ground. The omitted arithmetic and storage circuits
require the [connected bench](../dot8/bench.py) for data validation.

In the nominal reset, accept, accept, idle, accept test, all three bursts
delivered five pulses each. The first generator edge arrived
1,198.290–1,207.144 ps after the CPU clock. Within a burst, periods were
639.679–639.837 ps and high times were 328.878–329.580 ps. The driven
block port received 301.641–302.333 ps high. Skew between the eight
first-buffer pins reached 1.974 ps. The [checker](check.py) requires
the exact sequence at 10%, 50% and 90% of supply on twenty pins,
including the absence of partial pulses in reset and idle slots.
A second test keeps request high through two acceptances and reset,
then releases it for an idle slot before restarting.

The enable latch has 30 ps of setup and 133 ps of hold margin at its D
pin in the nominal test. The [TT Liberty bounds](../readout/liberty.py)
use measured 20–80% slew and 20 ps of uncertainty plus 12 ps per CPU
interval or 9 ps per low phase. Stability uses sampled 10/90% bands.
Releasing reset alongside request 350 ps before launch produces all
the pulses but **misses setup by 6 ps**. A separate 570 ps linear
request ramp centered at −750 and +485 ps gives 366 ps of setup
and 573 ps of hold margin with reset released 1,100 ps early.

The 50 cells occupy 336.5728 µm² before placement. Local loads total
150.28 fF. These effective shunts include estimated wire and delay
capacitance. No placement or capacitor implementation establishes the
area, precision or spread of these loads. Across all five nominal CPU
slots, integrating `v(burst_amps)` in amperes gives 8.121716 pJ, or
2.707 pJ per accepted instruction. The driver pair adds 8.595519 pJ
across the same three acceptances. Both exclude work by ideal input
sources and all other circuitry.

## Fit delays and check sensitivity

The [fitter](fit.py) measures the first clock, high and low intervals
and select offset in ngspice. It divides each signed timing error by
an approximate sensitivity in ps/fF, adjusts the corresponding shunt,
rounds to the selected grid and reruns the circuit. It stops when the
largest measured error reaches 0.3 ps, the grid stops changing or
eight simulations finish. The tolerance tests numerical convergence.
The 2 ps or 6 ps maximum steps and the effective loads do not support
a physical precision claim at that scale.

The [five-step inverter-load fit](fit.json) produces the default
`Trim()`. The [two-pulse example](pair.json) uses a shorter delay line.
The [independent loaded fit](loaded.json) starts with identical 4 fF
and 10 fF high and low settings on each full interval. Its maximum
target error drops from 44.81 to 0.13 ps in five trials. The sensitivity
tests below retain the original default trim.

The first numeric column gives measured generator periods in ps.
The remaining columns **project** margins from the
[prior powered DOT4 measurements](../root_drive/dot.json). They hold data
and internal clock delays fixed. Changing the block-port spacing over
three intervals shifts setup. Increasing the spacing over two intervals
reduces hold against the next launch. The read calculation translates
the prior 2,866.5–3,163.5 ps Q interval by the capture-edge displacement
and checks fixed 4,131 and 4,771 ps reads with ±20 ps guards.

| Change to the default generator | Period | Setup | Hold | Read |
| --- | ---: | ---: | ---: | ---: |
| Nominal | 639.679–639.837 | 112.940 | 6.625 | 35.893 |
| Round trim to 0.25 fF | 639.207–641.486 | 114.015 | 5.109 | 32.517 |
| Round to 0.5 fF | 636.127–640.301 | 109.588 | 6.300 | 39.202 |
| Round to 1 fF | 634.659–641.157 | 105.613 | 8.954 | 53.085 |
| Split every internal load across 20 Ω | 639.975–640.151 | 113.848 | 6.034 | 36.352 |
| Scale trim by −1% | 638.239–638.640 | 108.981 | 9.274 | 42.852 |
| Scale trim by +1% | 640.764–641.363 | 116.677 | 3.997 | 32.063 |
| Round to 0.25 fF, split across 20 Ω, then +1% | 640.566–643.278 | 118.623 | 1.847 | 25.412 |
| Scale trim by −5% | 631.949–634.353 | 92.580 | 19.853 | 62.900 |
| Scale trim by +5% | 645.085–647.593 | 131.587 | −6.604 | 7.733 |

Both 5% cases miss the ±6 ps interval screen. At 1 fF quantization
the closest interval is only 0.659 ps inside the limit and 0.618 ps
inside with a 1 ps step. The combined +1% case leaves less projected
hold margin than the 2 ps step. The perturbations scale the start,
tap and select shunts together. They leave transistor parameters and
fixed wire loads unchanged. They establish no process or yield bound.

## Drive the estimated ADD/SUB clock and capture bank

The [second fixture](control.py) fits a 760 ps interval, 380 ps high
and first rising edge 1,550 ps after the CPU clock. The load is
203.528 fF at `ctrl_clk`. This includes the [estimated CPU clock](../../../wave-rv32/surfing/physical/measurements/estimated-tt-760-255-cpu/results.json)
at 82.12 fF and 32 capture pins at 1.794 fF plus 2 fF wire each.
One `clkinv_2` feeds three parallel `bufinv_16` outputs. The selector
drives 12 fF. These loads are lumped. The circuit omits the CPU logic,
the flops themselves and extracted wires.

Both fits use two accepted slots followed by one idle slot for the energy
measurement. Energy per burst includes the idle slot, local generator,
drivers and both output loads. The two versions differ in when they start
switching the operand mux.

| Output | First clock (ps) | Period (ps) | Select after first clock (ps) | Energy per burst (pJ) |
| --- | ---: | ---: | ---: | ---: |
| [Buffered `ctrl_sel`](control.json) | 1548.250–1549.925 | 759.964–760.057 | 249.883–249.934 | 10.860 |
| [Direct `select`](direct.json) | 1548.485–1550.157 | 759.958–760.054 | 20.092–20.149 | 10.981 |

The [buffered fit](control_fit.json) adds two `clkbuf_4` devices on
`select`. The [direct fit](direct_fit.json) removes them and increases
the shunt on the upstream `clk` node from 2 fF to 18 fF before fitting.
The direct select rise takes 52.746–52.749 ps between 20% and 80%.
It falls 5,727.626–5,729.292 ps after the CPU edge. The clock screen
checks the enable latch, complete pulse sequences and ±6 ps around the
nominal interval and high and low widths. The buffered clock measured
757.337–762.602 ps at ±1% trim and failed at ±5% with 746.784–773.069 ps
intervals. A passing clock screen leaves
data selection, arithmetic and result capture to the integrated test.

## Reproduce

Run from `wave-physical` with Python 3.10+ and the sibling repositories.
The offline tests replay capacitance updates and timing projections.
They also check routed deck hashes when the route exists.

```sh
python3 -B -m unittest surfing.burst_clock.test_burst
```

For live runs, use [ngspice with KLU](../README.md#reproduce) and the
[registered dot route](../registered_route/README.md#reproduce-the-dot).
The recorded simulations used ngspice 45.2. Each command below uses
a separate build directory. Only the loaded fit and DOT4 check need
the registered route.

```sh
work=$(mktemp -d)
nice -n 15 python3 -B -m surfing.burst_clock.fit "$work/pilot"
nice -n 15 python3 -B -m surfing.burst_clock.fit "$work/pair" --count 2
nice -n 15 python3 -B -m surfing.burst_clock.fit "$work/loaded" --routed
nice -n 15 python3 -B -m surfing.burst_clock.check "$work/dot" --simulate
nice -n 15 python3 -B -m surfing.burst_clock.control "$work/cpu"
nice -n 15 python3 -B -m surfing.burst_clock.control "$work/early" --direct
```

The fitter writes `fit.json` with each measured step and exits 1 if
it cannot converge. Pass `--first`, `--period`, `--high` and `--select`
in ps, `--count` for one to five pulses and `--grid` in fF. For custom
loads, supply the deck callback and measured pins to `fit()` as in
[control.py](control.py). Only the five-pulse setting drains this DOT4
interface. The DOT4 check writes `results.json` and the CPU fixture writes
`control.json`. Both report the failing stresses separately from
their nominal exit status. To remeasure saved transients, omit
`--simulate` from the DOT4 check or add `--replay` to a fit or CPU command.
