# Capture surfing arithmetic with a register bank

[The test circuit](registered.py) clocks the input and output registers from
one source. On rising edge `n` each launch flop samples a single-rail bit.
A delayed copy of that edge starts the [timing spine](../pulses/chain.py)
after the input flops switch. Each [transmitter](../io/io.spice) emits a
pulse on one rail. The receiver stores each output pulse on an SR latch.
A second bank of positive-edge flops samples those latches on edge `n+2`.
The receiver holds its value until a new rail pulse writes it.

This follows the synchronous boundary in
[Winters and Greenstreet, §8.1](https://www.cs.ubc.ca/~mrg/mypapers/micro03.pdf#page=11)
with an inverter delay line in place of GasP and a separate persistent
receiver at the end of each data path. The `clkdlybuf4s25_1` and `clkbuf_4`
at each spine input are HD cells. Each boundary bit has one `dfxtp_1`.
Launch Q drives its transmitter and 1 fF. Each SR output drives a capture
D pin and 6 fF. Capture Q drives 6 fF. The
[shared HD translator](../reference/hd.py) substitutes the regular
360 nm SKY130 NFET model for the four special pass devices per flop and
approximates junctions with isolated 0.29 µm extensions.

The 2-bit adder uses direct clocks and changes external inputs on falling
edges. The baseline 2×2 tile borrows the
[104-sink clock tree](clock.json) of the routed
[`tile_cm3100`](../../../wave-lab/reports/calibration/README.md).
The nine clock buffers, six dummy loads, sink assignments and lumped
SPEF capacitances come from that layout. Each of the four spine delays
connects to the most common clock leaf in its group of 16 launch bits.
This checks register loading and skew on a specific tree. Its wire lengths
come from a much smaller static-cell tile. The surfing tile needs its own
placement and clock route.

## Register measurements

At each corner, the adder returned all 18 results two edges after launch.
The stream covered all 16 operand pairs and repeated both 0 + 0 and
3 + 3. The three logic levels finished before the next TX pulse. The
two-clock interface alone does not show overlapping waves in the pulsed
logic. The receiver slack columns include the timing budget.

| Adder | Period (ps) | Setup slack (ps) | Hold slack (ps) | Clock-to-Q range (ps) |
| --- | ---: | ---: | ---: | ---: |
| [TT](add2_tt.json) | 700 | 250.5 | 141.5 | 191.8–229.0 |
| [FF](add2_ff.json) | 490 | 240.5 | 29.5 | 122.1–138.9 |
| [SS](add2_ss.json) | 2600 | 1040.0 | 260.0 | 661.2–1037.7 |

### Registered 2×2 tile

The full circuit has 64 launch and 40 capture registers, four timing
spines and 16 logic levels. Each spine uses 0.95 µm NMOS devices in
all its inverter pairs. The operand sequence matches the
[compact pipeline](../reference/README.md). It includes five different
inputs and an immediate repeat of the fifth, then two drain clocks.
All six useful words returned on their assigned edges. The rate below
counts successive launches during that burst. The Q column gives the
latest settling time of the 40 outputs after the capture root edge.

| Corner | Period (ps) | M tiles/s | Setup slack (ps) | Hold slack (ps) | Q (ps) | Eight periods (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [TT](tile_tt.json) | 1200 | 833.3 | 179.425 | 617.845 | 815.873 | 3562.195 |
| [FF](tile_ff.json) | 800 | 1250 | 195.943 | 312.799 | 524.500 | 4072.316 |
| [TT, split clock tree](split/tile_tt.json) | 1000 | 1000 | 75.977 | 538.492 | 802.500 | 3601.754 |

At 1200 ps TT, 18–20 arithmetic gates from the preceding launch stayed high
while all 64 new TX rails rose. At the last TX rise the previous
result had at least one output bit available in every case, so the
[whole-word count](../../../wave-lab/reports/surfing/check/decode.py)
peaked at one. Four of the five useful handoffs still had two or four
output XOR gates waiting to emit their pulses. You can check this from
bits 8, 18, 28 and 38 in the archived rail timestamps. The last result
bits in those handoffs arrived 18.671–31.772 ps after the last TX rise.
At the first handoff the last result bit arrived 11.491 ps before the
last TX rise. At FF, 4–9 old arithmetic gates were still high, but all
old results had risen 29.261–62.674 ps before the last new TX rise.

The [clock probe](probe.py) connects all 104 clock pins to the borrowed
tree, loads Q with 6 fF and drives the four spine inputs, each with a
single shaped tap and 14 fF load. Four clock edges exercise a shared D
transition in both directions. The
[initial screen](widths.json) rejected the 4300 ps SS period before the
data-path simulation. At one leaf the clock rose in 616 ps and stayed
high for only 1652.784 ps. The high-width check reserves 1779 ps for the
cell at up to 650 ps transition plus 28 ps for timing uncertainty and
clock-source error. The SS generator uses 4800 ps as a candidate. The
full registered tile has no SS measurement.

### Separate launch and capture branches

The `--split` option advances the launch clocks to give the pulsed logic
more time before capture. Four existing leaf buffers now connect directly
to the source, each serving 16 launch flops and one spine. The other four
leaves stay behind the shared buffer and each drive 10 capture flops.
The nine buffers, six dummy cells, leaf loads and all arithmetic devices
remain in the circuit. The source now drives five `clkbuf_4` inputs and
71.5108 fF, up from one input and 35.7554 fF. The extra capacitance is
an estimate for the new launch routes. The source still forces a 30 ps
ramp. Its physical driver and the new routes remain unmodeled.

The [split TT clock probe](widths_split.json) at 1000 ps measured
159.907–170.383 ps to launch and 445.494–463.542 ps to capture from
each root rising edge. The shortest leaf high and low times exceeded
their budgets by 50.917 and 46.826 ps.

In the [full tile transient](split/tile_tt.json), each new input finished
rising **128.235–148.881 ps before the first preceding output bit rose**
across the five useful handoffs. That gives two whole words in flight.
At each handoff 23–26 previous arithmetic pulses stayed high through
the input rise span and 28–31 arithmetic gates still had pulses to emit.
Each capture leaf rose at least 275.152 ps after the latest launch leaf
on the same root edge. The shortest clock high and low times across the
eight leaves were 476.911 and 498.824 ps, leaving 50.911 and 46.824 ps
after the timing budget. These values apply to the six-word TT stream.
The split branches have no FF, SS or local variation measurement.

## Shorter timing path on one output

A [separate test](cone.py) connects each spine directly to its
`clkdlybuf4s25_1` and uses 0.80 µm NMOS devices in the first two
inverter pairs and 0.95 µm in the rest. The
[1100 ps TT run](cone.json) exercises the 36 gates on all 16 levels
leading to bit 0 of the first sum. Between successive useful
launches the last of the eight new TX pulses crossed half supply
55.496–77.143 ps before the old output rail crossed it. The receiving flop
captured 0, 0, 1 and 0 on the assigned edges. Its setup and hold
margins were 104.288 and 689.712 ps.

This circuit retains all 104 clocked flops but connects only the eight
relevant launch bits to transmitters. Unused launch outputs drive 6 fF.
The other 39 capture inputs are grounded. Each removed fanout adds 5 fF
on the retained data rail. Clock branches use the distribution tree's
unused-slot padding. Unused taps drive a 14 fF dummy load and the other
three spines stop after the third tap. This test cannot establish a
period for all 40 outputs.

## Capture checks

The source has 50% duty and 30 ps linear edges. The tile changes external
data one fifth of a period before each source rising edge. The initial
high receiver clear falls from 100 to 130 ps. The clock starts at one
period. Both register banks lack reset. The first two capture edges must
return zero. Two extra clocks with the last input held drain the useful
results. These clocks still generate and propagate pulses.

[The checker](check.py) pairs each launch with the second subsequent edge
on **each physical capture pin**. It checks the external inputs and SR
outputs around the corresponding local flop clocks. A pin counts as
stable while its samples remain below 10% or above 90% of supply. Every
TX input must be stable from 20 ps before the launch pulse reaches 10%
until at least 20 ps after the pulse falls below 10%. Every data cell
must send one full pulse on the correct rail, including repeated values.
All captured bits must settle by 90% of the source period after the
capture root edge. The checker verifies each register transition from
the first sampled word through the end of the transient.

[The Liberty screen](limits.py) takes the worst rising or falling constraint
in the [bounded slew range](limits.json) at each corner. Bilinear
interpolation attains its extrema at the corners of the rectangle in
the first table interval. The checker rejects measured 20–80% D or clock
slews outside the range. Hold is clamped to at least zero. The timing
budget includes 20 ps uncertainty per check and the
[lab duration allowance](../../../wave-lab/reports/calibration/README.md#clock-and-area-accounting)
of 5 ps plus 1000 ppm rounded up. Setup uses two full-period allowances
at the output and one at the input. Hold and TX trailing margin use one.
Both flop clock widths use one half-period allowance. These budgets
screen measured intervals at nominal duty. They do not inject jitter.

For the [registered compact comparison](../reference/README.md),
`d_pre_ps` and `d_post_ps` give the shortest sampled stable D intervals
before and after the 40 capture clocks for each tile result.
`clocked_burst_pj` integrates the modeled supply from the first root
edge through eight periods, including both drain clocks. The report
separates energy before and after those periods. The 1200 ps TT run consumed
another 463.254 pJ in the two following periods as the last pulses
cleared. The model excludes energy from ideal root and data drivers,
calibration and external clock generation. This burst includes pipeline
fill and drain.

## Reproduce

Run from `wave-physical` with the sibling checkouts, Python 3.10+ and
ngspice. The first run fetches the pinned transistor models. The full
tile transient is much slower than the adder.

```sh
python3 -B surfing/sync/registered.py add2
python3 -B surfing/sync/probe.py
python3 -B surfing/sync/cone.py
python3 -B surfing/sync/registered.py tile --corner tt
python3 -B surfing/sync/registered.py tile --corner ff
python3 -B surfing/sync/probe.py --split
python3 -B surfing/sync/registered.py tile --corner tt --split --period 1000
python3 -B -m unittest discover -s surfing/sync
```

Use `--corner ff` or `--corner ss` for the other cell corners. A fresh
run creates `build/surfing/sync/NAME_CORNER/` with the SPICE deck,
model cards, log, binary waveform and `results.json`. Use `--reuse` to
verify the inputs and read the saved waveform. Use a fresh `--out`
directory when changing `--period` or `--step`. Pass `--direct` to
`registered.py` to use the shorter driver and tapered spine on the
whole data path. The split and direct variants append `_split` and
`_direct` respectively to the default directory name.

The [clock extractor](clock.py) requires the original local
`tile_cm3100` build with its archived netlist and SPEF hashes.
Set `SKY130HD` to the [HD library directory](../../README.md#map-and-time-the-designs)
to regenerate the Liberty constraints. Both comparisons are silent
when their inputs agree.

```sh
python3 -B surfing/sync/clock.py | cmp - surfing/sync/clock.json
python3 -B surfing/sync/limits.py | cmp - surfing/sync/limits.json
```
