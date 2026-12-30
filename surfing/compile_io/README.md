# Clock a compiled SKY130 pulse circuit

Use the [same lowered graph and packed vectors](../compile/README.md)
for a generated interface with transparent-low input latches and
positive-edge output flops. The compiler keeps the graph's signal order
and dual-rail polarity. Every output uses the same clock topology,
capture index and read delay.

## Try the adder

From `wave-physical`, prepare the lowered examples as described in the
[core route guide](../compile_route/README.md). Set up the
[ngspice model cache](../README.md#reproduce) and use fresh directories.
The commands below train with estimated wiring. They write the selected
setting before loading the separate holdout vectors.

```sh
d=../wave-eda/build/surf_lower
top=add8_wave
work=$(mktemp -d)
nice -n 12 python3 -B -m surfing.compile_io "$d/$top.json" "$d/$top.hex" \
  --auto --holdout "$d/${top}_holdout.hex" --out "$work/estimated"
```

Expect a rejected 720 ps trial, then a 730 ps selection. Each trial
writes `run.sp`, `run.log`, `trace.raw`, `results.json` and, when
available, `pins.json`. The parent directory contains `schedule.json`
and the hash-bound `frozen.json` if training succeeded. Exit status 1
means a failed electrical check or no accepted setting. Exit status 2
indicates an invalid input or run error.

For **extracted wiring**, first [place](PLACEMENT.md) and
[route](ROUTING.md) the registered variant. Point `--route` at the
result. The checker rejects a route of just the original core.
This command reruns the search on the new wires. Use
`top=small_hd_wave` for the Hamming circuit.

```sh
route=build/surfing/compile_io
nice -n 12 python3 -B -m surfing.compile_io "$d/$top.json" "$d/$top.hex" \
  --route "$route/$top" --auto --holdout "$d/${top}_holdout.hex" --out "$work/extracted"
```

Supply a fixed setting instead of `--auto` to check a particular
latency. Capture word `n` using the local clocks derived from root
`n+k`, then read all ports `delay` ps from that same root.
For example, this command repeats the estimated-wire holdout at
`k = 2` and `delay = 912` ps, or 2372 ps after launch.

```sh
nice -n 12 python3 -B -m surfing.compile_io "$d/add8_wave.json" "$d/add8_wave_holdout.hex" \
  --period 730 --capture 2 --read-after-capture 912 --out "$work/fixed"
```

Add `--stage` to emit the deck without simulation, or `--measure-only`
to remeasure a matching directory. Use `--corner tt`, `ff` or `ss`
for the corresponding devices and timing limits. Arithmetic defaults to
Folded. Use `--weak` or `--tight` consistently for `surfing.compile_io`,
`surfing.compile_io.inventory` and `surfing.compile_io.route`. Each
arithmetic library needs its own route. Narrow and HD cells keep the
same functions and drive strengths.

For a fixed schedule, `--high-ps` sets the clock high time independently
of the period. Both pulse widths must exceed the 80 ps ramp. The
external data ramp must fit between the falling and rising clock
crossings. A wider low phase permits data changes more than half a
period before the rising edge. For these early changes the checker
locates each D ramp relative to the specified data phase and still
compares it to the actual transmitter pulse edges. Use
`--drain N` to repeat the final operand for exactly `N` extra clocks,
at least the capture index. This replaces the default tail of at least
five periods with the longest of the core's depth allowance, the clock
high time plus 400 ps and the read delay plus 200 ps. The checker
still requires a quiet end to the transient.

## What the compiler adds

[The adapter](interface.py) validates the core netlist, creates the HD
cells, and returns the graph, SPICE device connections and placement
groups. It has no circuit-name dispatch. Input and capture widths can
differ. Ordered physical input pairs sharing a logical bit through
`input_bits` use one latch and one final data driver for that bit.

* Each external data pin drives a `clkinv_4`, a `dlxtn_1` latch and a
  `bufinv_16`. The two inversions restore the original bit. A
  `clkbuf_4` drives up to eight latch gates.
* Each timing chain starts with a `clkbuf_4` and two `clkinv_4` stages.
* A `clkbuf_4` feeds up to two capture leaves. Each leaf uses a
  `clkinv_4` and a `clkinv_2` and clocks up to two `dfxtp_1` flops.
  Each flop samples its own SR output and drives a 6 fF port load.

All clocks originate at one ideal block input. Data and clock sources
have 80 ps linear ramps. The supply and clear are ideal. The
[powered clock check](POWERED.md) adds an upstream driver to a
separate copy of a registered transient.
[Clock checks](clocking.py) measure high and low times, peak, delay,
20–80% slew and same-cycle skew at every HD clock stage, both drivers
and sinks. Inverted groups use `VDD − V` so each active pulse has the
same reference edge. Pulses must cross 10%, 50% and 90% in order.
The [limit tables](clock_limits.json) bound the sum of wire and known
HD pin capacitance and use the smallest transition limit across these
HD cells. Custom spine pins have no HD Liberty capacitance. They load
the circuit through their actual transistors and are counted separately
in `custom_pins`.

[Estimated wires](bench.py) retain the compiled rail and timing loads
and distributed timing tree. They use 20 Ω per remaining sink
connection, with 1 fF at each end of a connection touching an HD cell.
This keeps separate pins for the waveform checks. With `--route`, the
coupled signal SPEF replaces the wire estimates. In either case the
source clock is external. Supply energy includes the burst, held drain
cycles and tail, excluding work done by the ideal input sources.

## Select and check one setting

[The selector](schedule.py) starts with the compiler's default period
and capture index 2. The high time is half a period rounded down to
whole ps. At TT and FF the first root rises at 200 ps and data changes
one fifth of a period before each later edge. At SS the first root
rises at the later of 200 ps and half a period, and data changes one
third of a period before each later edge. This gives the slower SS
input path more setup time. The first word is present from time zero
and clear falls at 115 ps in all three cases. The default read follows
the selected root by 1.25 periods. Timing offsets round toward zero.
The final operand repeats on at least three drain clocks.
For each candidate index, the measured latest settling time plus
setup sets a lower period bound. The earliest next transition less
hold sets an upper bound. A longer period can violate hold.
The selector proposes a common timing point and reruns the entire
circuit. `--max-trials` bounds the search, with three by default.

The [checker](check.py) tests the generated pulses, reset, gate inputs,
actual latch and transmitter pins, DFF inputs and all registered outputs.
The [sequential constraints](../registered_pvt/README.md) bound setup
and hold over measured 20–80% slew ranges and both data directions.
They include 20 ps uncertainty and interval allowances. The fixed read
and both offsets of ±20 ps must match every useful result. A diagnostic
asynchronous read or an alternative candidate alone cannot qualify a run.

With `--balance`, the selector also adjusts one data phase for the entire
bank. It uses the smaller measured latch and transmitter margins on
either side, projects them onto each proposed period, then maximizes
the smaller side on a 5 ps grid. The ramp must fit in the low phase.
Training and holdout must each retain two simulation steps beyond the
four input timing guards. The [broader example bursts](bursts.py)
add six high-switching launches to the original training set and reserve
eight distinct words in complementary pairs. These words exclude the
original training and holdout sets and the expanded training set. The
answers come from the independent example arithmetic. Complementing
both inputs preserves Hamming distance, so the eight Hamming inputs
exercise four result values with a repeat of each.

```sh
top=small_hd_wave
python3 -B -m surfing.compile_io.bursts "$top" "$work/bursts"
nice -n 12 python3 -B -m surfing.compile_io "$d/$top.json" "$work/bursts/train.hex" \
  --route "$route/$top" --auto --balance --holdout "$work/bursts/holdout.hex" \
  --out "$work/balanced"
```

Use `--phase-ps` with a fixed setting to reproduce the frozen signed
offset. A failed holdout stays failed. The selector never retries
using its measurements.

To defer a holdout, run `--auto` without `--holdout` and retain all
training files, including each `trace.raw`. The [Python replay API](replay.py)
accepts `resume(g, rows, work, source, holdout=loader, ...)`, where
`source` contains the passing training-only `schedule.json` and `work`
is a fresh directory outside it. Supply the original graph, training
rows, route and search options. Replay rebuilds every deck and model,
remeasures the stored traces and checks all accepted and rejected
settings before calling `loader()`. Only the new holdout runs in
ngspice. Its words must be disjoint from training by default.
Keep the original directory as long as the replay needs its linked
training traces.

## Registered holdouts at TT

These [Folded](../cell_shrink/README.md) runs use 1.8 V at 25 °C and
a maximum 5 ps time step. All selections capture on edge `n+2`.
Times in the table are ps. The read is relative to launch.
Setup and hold are the minimum flop margins after applying the
constraints. TX lead is the smallest excess over the 20 ps required
before a transmitter pulse. Energy per clock divides the total supply
energy by all launches, including the three drain clocks.

| Circuit and wires | Period | Phase | Read | Setup / hold | TX lead | pJ/clock | Verdict |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [Adder, estimated](evidence/estimated-add8/schedule.json) | 730 | −146 | 2372 | 23.807 / 311.206 | 15.054 | 39.128 | Pass |
| [Adder, estimated, balanced](evidence/estimated-add8-balanced/schedule.json) | 730 | −235 | 2372 | 28.807 / 331.199 | 69.376 | 40.048 | Pass |
| [Adder, routed](evidence/routed-add8/schedule.json) | 785 | −157 | 2551 | 22.516 / 298.381 | 31.606 | 41.300 | Pass |
| [Hamming, routed](evidence/routed-small_hd/schedule.json) | 675 | −135 | 2193 | 241.454 / 16.548 | −3.620 | 15.066 | Fail |
| [Hamming, routed, balanced](evidence/routed-small_hd-balanced/schedule.json) | 650 | −185 | 2112 | 241.466 / 16.571 | 41.207 | 15.759 | Pass |

The initial 720 ps adder trial missed setup by
[1.199 ps with estimated wires](evidence/estimated-add8/trial-0/results.json)
and [110.504 ps after routing](evidence/routed-add8/trial-0/results.json).
The estimated search reused the measured 720 ps waveform after matching
the generated deck and rechecking its pin events. The [routed adder](evidence/routed-add8/holdout/results.json)
returned 54 of 54 bits. All six registered words shared the read
interval 2099.5–2692.5 ps. The latch and flop setup/hold budgets were
188/26 and 168/32 ps, respectively. The 44.139 fF root load included
HD input pins. The maximum same-cycle skew was 0.805 ps at the latch
gates and 32.200 ps at the flops.

For the balanced estimated adder, the 12 training words yielded all
108 expected bits. Reinterpreting that same trace at [one cycle](evidence/estimated-add8-balanced/wrong-cycle.json)
instead of two gave 66 wrong bits. The frozen two-cycle schedule
returned 72 of 72 bits on the eight-word holdout.

On [routed Hamming](evidence/routed-small_hd/trial-0/results.json),
flop D7 was unsettled at clock 2 with a 720 ps period. At 675 ps
the six training words cleared the TX lead guard by 2.059 ps. The
[holdout](evidence/routed-small_hd/holdout/results.json) returned
48 of 48 bits, but transmitter 22 had only 16.380 ps of lead on
launch 2, counting from zero. This setting fails the input check.

With 12 training words, the Hamming selector rejected 720 ps at D1
on clock 7. The [650 ps trial](evidence/routed-small_hd-balanced/trial-1/results.json)
cleared the TX lead and trail requirements by 41.274 and 49.157 ps.
The [eight-word holdout](evidence/routed-small_hd-balanced/holdout/results.json)
returned all 64 bits over a common interval of 1822.5–2318.5 ps.
Its latch and flop setup/hold budgets were 188/26 and 157/32 ps.
The root load was 42.185 fF. Maximum skew across the latch gates
was 4.403 ps and across the capture clocks was 0.960 ps.

Two additional Hamming checks used the same frozen timing. The
[six previously failing words](evidence/routed-small_hd-balanced/prior-inputs/results.json)
returned 48 of 48 bits with 41.215 ps TX lead margin. For the
[second disjoint burst](evidence/routed-small_hd-balanced/transitions/results.json),
the vector generator ranks 2048 groups of eight fresh words by
reference output changes. It requires at least one rise and fall at
every input and output bit. The selected words produced 83 input
and 38 output bit changes, 64 of 64 correct bits, 241.455 ps setup
margin and 26.141 ps hold margin. The two checks used 14.918 and
15.061 pJ per clock. This coverage applies to the measured bursts
and the stated corner.

After generating the broader Hamming bursts above, repeat the two
fixed checks from `wave-physical`.

```sh
for burst in prior-inputs transitions; do
  vectors="$work/bursts/transitions.hex"
  if [ "$burst" = prior-inputs ]; then vectors="$d/small_hd_wave_holdout.hex"; fi
  nice -n 12 python3 -B -m surfing.compile_io "$d/small_hd_wave.json" "$vectors" \
    --route "$route/small_hd_wave" --period 650 --phase-ps=-185 --capture 2 \
    --read-after-capture 812 --out "$work/$burst"
done
```

## Check the evidence

From `wave-physical`, check [the area inventory](areas.json), the
clock loads and the registered pin events. Set
[`SKY130HD`](../../README.md#map-and-time-the-designs) to include the
HD LEF and Liberty comparisons. The inventory command takes any lowered
graph without needing test vectors or placement.

```sh
python3 -B -m unittest surfing.compile_io.test_interface surfing.compile_io.test_evidence
python3 -B -m surfing.compile_io.inventory "$d/add8_wave.json" "$d/small_hd_wave.json"
```
