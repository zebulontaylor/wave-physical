# Suppress three redundant DOT8 launches

A [packed DOT8 command](../dot8/README.md) sends the low and high halves of two
operands through one four-product engine. Its five clocks capture the two
partial sums on rising edges 3 and 4, counting from zero. The original engine
also launches three copies of the upper half. The [optional gate](adapter.py)
stops those copies at the input to the timing spine. The burst generator,
32 input latches, ten output flops and two groups of shadow clocks keep all
five pulses.

## Connected DOT8

The [matched 9.41 fF runs](cpu_trim/comparison.json) used **53.62% less
energy** with the gate. Both circuits delivered 186 and 130 at 7.0 ns,
then 900 and 900 at 13.2 ns. Most of the energy difference appears
after the second launch in each slot. The peak changed by only 1.1%.

![Integrated energy and measured launch and capture pulses over both commands](cpu_trim/energy.svg)

| Measurement at 9.41 fF select trim | Original | Gated |
| --- | ---: | ---: |
| Supply energy over 13.98 ns (pJ) | 739.945 | 343.180 |
| Energy per command including reset and final idle (pJ) | 369.972 | 171.590 |
| First / second active slot energy (pJ) | 366.346 / 362.838 | 168.281 / 164.138 |
| Mean power during the two active slots (mW) | 58.805 | 26.808 |
| Sampled peak power (mW) | 134.493 | 133.015 |
| TX lead / trail margin (ps) | 19.502 / 24.773 | 15.966 / 34.651 |
| Capture setup / hold margin (ps) | 133.337 / 51.439 | 134.458 / 50.383 |
| Worst skew on early / late capture clocks (ps) | 6.302 / 1.804 | 6.265 / 1.797 |
| Ordered dual-rail driver pulses | 3,060 | 1,224 |

The [connected comparison](connected.py) drives two adjacent commands
through the same registered DOT4. Both circuits use TT, 1.8 V, 25 °C,
5 ps maximum steps and the same effective select capacitance. The
13.98 ns interval includes 800 ps for reset and the first request,
two 6.2 ns slots and a final 780 ps with the request low. Integrating
`-1.8 × i(vdd)` over those intervals gives the supply energy.
The sole supply powers the burst generator, input flops, multiplexers,
driver, arithmetic, staggered capture flops and shadow bank. The host
drives ideal clock, request, reset and data pins. A host adder and the
rest of the CPU lie outside this comparison.

The [DOT8 checks](../dot8/verify.py) cover local setup and hold,
transmitter lead and trail, pulse order, return to spacer and fixed-time
reads of the two 10-bit partials. The comparison checks pulse
counts and placement at 10%, 50% and 90% of supply on 341 common pins
and two new gate pins. Each of the 274 timing loads must receive just
the first two pulses per command. Each launch latch and capture flop
must keep all five.

With the gate, the weakest pulse reached 1.674 V and the worst
inter-pulse reset fell to 0.023 V. The control settled low at least
77.573 ps before pulse three and high 1,383.281 ps before the next
burst. As select returned low, 43 high latch inputs dipped outside
the 90% band. The lowest reached 1.203 V. The transmitter data held
above 1.794 V through those dips.

The coupled network retains 890 nets, 2,419 resistors and 6,656
coupling capacitors from the registered DOT4 route. The wrapper and
gate use transistor models with estimated wiring. The original assembly
contains 816 cells occupying 17,804.576 µm². The gate brings it to 823
cells and 17,869.6384 µm². Each case records the same source hardware.
`gated_hardware` includes the cell substitution.

### Original select timing

With the original [14.41 fF select trim](cpu/comparison.json), both
circuits delivered the same partials at the same CPU edges.
The gated circuit used 343.217 pJ compared with 739.984 pJ, a reduction
of 53.62%. The added load moved select later by 4.54 ps. TX18 had valid
data 20.12 ps before the second launch. That leaves only **0.12 ps**
beyond the 20 ps guard, down from 8.74 ps. This positive slack is
smaller than the maximum simulation step. The comparison flags it in
`guard_below_step`. Lowering `Cburst_set_n` to 9.41 fF in **both**
circuits moved select about 12 ps earlier. The resulting 15.966 ps
minimum margin applies to these two nominal commands. Timing at other
process, voltage and temperature corners remains unmeasured.

## Timing network alone

In a [timing-only transient](timing/results.json), suppressing the last three
launches reduced VDD energy by **43.989 pJ (49.83%)** over 7.8 ns. This covers
one active command, the following idle host edge and the return to quiet.
The comparison uses TT, 1.8 V, 25 °C and a maximum step of 5 ps.

| Measurement | Original | Gated |
| --- | ---: | ---: |
| Supply energy (pJ) | 88.276 | 44.287 |
| Mean power (mW) | 11.317 | 5.678 |
| Sampled peak power (mW) | 32.043 | 30.612 |
| Pulses per timing load | 5 | 2 |
| Pulses per capture flop | 5 | 5 |
| Maximum skew at 32 launch inputs (ps) | 36.192 | 36.147 |
| Maximum skew at seven early capture clocks (ps) | 6.263 | 6.259 |
| Maximum skew at three late capture clocks (ps) | 1.784 | 1.749 |
| Guarded minimum capture high / low margin (ps) | 84.189 / 88.301 | 83.829 / 88.304 |

The [fixture](spine.py) keeps the transistor models for the timing ladder,
12 taps, fanout trees and all ten capture flops. It keeps 774 wire resistors
and 3,503 capacitors across 149 original nets. Coupling to omitted wires
sees ground. The ten receiver outputs driving capture D are held at zero.
The 32 input latch clocks each see 1.745 fF of pin load. The 242 assist
inputs and 32 transmit inputs use the [tree load model](../tree/README.md)
with 3 fF per assist or 6 fF per transmitter, plus the metal capacitance
incident on each pin in the generated cell. Each flop drives the original
output wire and 6 fF.

Every timing load and tap received the expected number of pulses at 10%,
50% and 90% of supply. The gate moved the two useful launch edges by
+1.711 to +2.021 ps at the transmit inputs. Capture edges moved by +0.537
to +1.486 ps. Shifts below the maximum timestep are interpolation results.
The [TT width checks](../readout/liberty.py) use measured 20–80% clock
slews. Holding D low removes data setup and hold tests from this fixture.
The energy comparison excludes switching in the transmitters, arithmetic,
receiver latches, operand multiplexers and shadow bank.

## Gate timing and restart

The [registered dot route](../registered_route/README.md) has one
`clkbuf_4` named `xsp0` dedicated to the timing spine. A `nand2_2` followed
by an `inv_8` replaces that buffer between `pin_xsp0_a` and `sp0`. The
upper-word select passes through five `clkdlybuf4s25_1` cells and a
`clkinv_2` to form `permit`. It falls during the low gap between the second
and third clocks. A separate request latch in the
[burst generator](../burst_clock/generator.py) handles idle commands.

The added gate uses 72.5696 µm² of HD cells. Removing `xsp0` leaves a
**65.0624 µm² net increase**. Each delay stage has 2 fF of estimated wire.
The final permit wire uses 80 Ω with 4 fF on each end. The NAND output
has 1 fF. The added input load shares the existing select node. All other
wires retain their original parasitics. Replacing the buffer changes its
footprint, pin positions and fanout. A physical implementation needs new
placement, routing and extraction.

The [six-slot screen](pilot/screen.json) uses reset, two consecutive
commands, idle, restart and idle at 6.2 ns per slot. The maximum step is
3 ps. The eight clock receivers and their output wires use the
[first-stage model](../root_drive/README.md#screen-the-first-clock-stages).
Each capture branch received 15 pulses and the timing branch received six.
Skew among the eight root inputs increased from 1.978 to 2.264 ps. The
select rising edge moved by +4.525 to +4.527 ps.

The [9.41 fF screen](pilot_trim/screen.json) passed the same restart
sequence. This check covers the first clock stages. The full arithmetic
comparison exercises adjacent commands and the final idle edge.

| Minimum interval across three commands | 14.41 fF (ps) | 9.41 fF (ps) |
| --- | ---: | ---: |
| Second clock below 10% until permit leaves 90% | 131.042 | 118.961 |
| Permit below 10% until third clock reaches 10% | 65.456 | 77.532 |
| Fifth clock below 10% until permit leaves 10% | 1815.030 | 1815.020 |
| Permit above 90% until next active clock reaches 10% | 1381.611 | 1381.603 |

These intervals include both ramps and must each clear the 26 ps
[transmitter hold guard](../readout/REGISTERED.md#choose-the-input-phase)
used here as an experimental control margin. The gate depends on the
relative delay of select and clock. A change to the burst trim, wire
loads, devices or supply can move its transition inside a pulse.

This shorter circuit stops before the timing ladder. Its VDD energy rose
from 30.149 to 30.907 pJ at 14.41 fF and from 30.099 to 30.858 pJ at
9.41 fF over 37.2 ns, an overhead of 0.253 pJ per command.
The timing-only comparison above already includes this gate. The two
experiments have different loads and sampling windows.

## Replay and regenerate

Run from `wave-physical`. The offline checks replay the saved pin crossings,
reintegrate the original current samples and reject changes such as an
extra runt pulse or a missing capture. The compressed current records
contain little-endian doubles for time in ps and signed `i(vdd)` in A.
Records for the gated clock fixtures include a third column for current
delivered to the new circuitry. Its energy is already included in VDD.
The connected runs use a single supply and two columns for both cases.

```sh
python3 -B -m unittest surfing.burst_energy.test_burst_energy
python3 -B -m surfing.burst_energy.audit
python3 -B -m surfing.burst_energy.timing
python3 -B -m surfing.burst_energy.connected
python3 -B -m surfing.burst_energy.connected --output surfing/burst_energy/cpu_trim
```

Live runs require [ngspice and the device models](../README.md#reproduce)
and the [registered dot layout](../registered_route/README.md). The added
[NAND model](nand2_2.spice) uses [the same converter](../reference/hd.py)
on the [pinned public NAND2 source](https://github.com/fossi-foundation/skywater-pdk-libs-sky130_fd_sc_hd/blob/9cb2d7cb8ed4619094263614039a61b6b2d22a88/cells/nand2/sky130_fd_sc_hd__nand2_2.spice).
The source SHA-256 is
`90624697a8d4d7f5864eb3b1bdb776a791b3c745d961beb95e166819bce1490e`.

```sh
work=$(mktemp -d)
nice -n 15 python3 -B -m surfing.burst_energy.screen "$work/pilot" --simulate --select-ff 9.41
nice -n 15 python3 -B -m surfing.burst_energy.spine "$work/timing" --simulate
```

Each command compares two fresh transients in `original/` and `gated/`.
The summaries are `pilot/screen.json` and `timing/results.json`. Omit
`--simulate` to analyze a completed pair again.

The full comparison consumes the matching DOT8 work folder. Keep its
`run.sp`, `trace.raw`, log and `results.json` until both runs finish.
The comparison writes `comparison.json`, current samples and clock
crossings under the gated work folder. Use `--output DIR` to write
these elsewhere.

```sh
nice -n 15 python3 -B -m surfing.dot8.bench "$work/original" --case cpu --simulate --select-ff 9.41
nice -n 15 python3 -B -m surfing.burst_energy.connected "$work/original" "$work/gated" --simulate --select-ff 9.41
python3 -B -m surfing.burst_energy.plot "$work/gated"
```

To reproduce the original timing, use a fresh work folder and omit
`--select-ff` from all three commands that set it. The timing-only
fixture always uses the original 14.41 fF setting.
