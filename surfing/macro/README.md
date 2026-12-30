# Routed two-bit surfing arithmetic

The [eight-stage adder](eight.json) accepted all 16 unsigned operand
pairs at each of three process corners, with the clock period selected
separately at each corner. In every adjacent pair,
all four inputs of the new addition rose before the first result bit
of the previous addition. The old high XOR and majority carry were
active during the new launch. The receiver held the correct three-bit
sum throughout a 40 ps interval around the second root edge after
each launch.

The [layout generator](route.py) also builds a smaller five-stage
adder. At 1.8 V and 25 °C it accepted additions at 680 ps intervals.
The two additions overlapped inside the arithmetic by at least 25.58 ps
even though the earlier result had begun to rise. The
[standalone multiplier](#multiply-two-unsigned-two-bit-operands) uses
the same pulse and storage cells.

## Follow a word

Hold `d1:d0` for A and `d3:d2` for B. A rising `clk` produces a short
`f0` pulse to launch all four [transmitters](../io/README.md).
Each sends a positive pulse on either its true or false wire. Both wires
return low between launches. The [traveling clock](../pulses/README.md)
uses 0.95 µm NMOS and 1.90 µm PMOS inverters. One shaper per stage
combines that clock with its delayed complement.

| Timing tap | Operation |
| --- | --- |
| `f1` | Form the low XOR and carry. Relay both high bits. |
| `f2`, `f3` | Relay all four pairs twice to extend the transport path. |
| `f4` | Form the high XOR and majority carry. Relay the low sum and incoming carry. |
| `f5` | Combine the incoming carry and high XOR. Relay the outer sum bits. |

The layout implements the [adder graph](../arithmetic/add2.py) with
`links=2`. The timing pulses assist evaluation. Each logic rail resets
through local feedback. The last three pairs drive static receivers
holding `q2:q0`. Assert `clear` high with both receiver inputs low. A
missing pulse can leave the old value stored, so the [checks](measure.py)
also follow every internal pulse and every change in Q.

## What the layout includes

Six 5.44 µm rows contain 52 [custom cells](../layout/README.md). The
cell footprints sum to 2,247.16 µm². The full outline, including both
side straps and the exposed halves of the outside power rails, is
85.56 × 32.98 µm, or 2,821.77 µm². Adjacent rows share metal 1
supply strips over continuous local interconnect, with one contact per
0.46 µm site. Metal 2 straps join these strips at both ends. Every cell
keeps its well and substrate taps. Signal pins on metal 2 reach vertical
metal 3 and horizontal metal 4 routes through explicit via cuts.

The [extraction check](extract.py) compares Magic's transistor netlist
before and after writing and reading back the flat GDS. It matches all
four device terminals, model, length and width against the schematic,
summing parallel widths and allowing source and drain exchange. The
704 schematic devices use 732 separate drawn transistors. The simulation
retains each finger's extracted junction areas and perimeters.

The distributed resistance pass covers all 341 nets, including the
supplies, with a 1 Ω simplification threshold. Each original net must
correspond to exactly one connected resistor network. Collapsing the
networks must recover every transistor terminal and all signal coupling
values. The adder deck contains 4,988 resistors and 6,154 positive
capacitors. Magic distributes substrate capacitance across the network
and attaches each inter-net coupling capacitor to one node on either
net. The decks retain these couplings. Only the three 6 fF external Q
loads are added to the extracted circuit.

Magic's full DRC and the separate KLayout rule deck reported zero
markers. Neither check establishes full-chip density, antenna compliance
or foundry signoff.

The five arithmetic gates occupy 460.44 µm². Six alignment buffers add
480.46 µm² and the two extra rows of relays add 640.61 µm². The timing
chain and shapers occupy 335.32 µm², and the transmitters and receivers
occupy 330.32 µm². The transport stages consume more cell area than the
XOR, AND and majority gates combined.

## Measure timing

The [simulations](run.py) use a 50% duty root clock, 30 ps linear edges
and ideal clock, operand and clear sources. Inputs change a quarter
period before each new root edge. One ideal supply pair drives the left
straps. The process, voltage and temperature change by row, while the
interconnect extraction stays fixed. The launch period is selected
separately for each corner.

| Process, supply, temperature | Interval (ps) | Common Q window (ps) | Read (ps) | Minimum overlap (ps) | VDD energy per sum (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: |
| TT, 1.80 V, 25 °C | 680 | 1157.5–1647.5 | 1360 | 25.58 | 6.46 |
| FF, 1.95 V, −40 °C | 430 | 772–1070.5 | 860 | 32.21 | 7.06 |
| SS, 1.40 V, −40 °C | 2040 | 3488–4998 | 4080 | 118.92 | 4.45 |

Each [stream](results.json) uses every operand pair once, in the same
order across corners. The Q window intersects the sampled intervals
within 10% of the expected level around the read time, across every
bit and word. Overlap intersects the three active result pulses of word
`n` with the low sum and carry pulses of word `n+1` at half supply,
taking the minimum over 15 consecutive pairs. The 280 receiving transistor
gates on the data and tap wires must see the same pulse counts as the
labeled metal probes. Each active pulse must reach 90% of supply and the
signal must drop below 10% between pulses on the same wire.

The TT stream launches 1.47 billion additions per second. From the
first launch to the last two-period read, 16 sums take 17 periods,
or 11.56 ns. This rate assumes continuous operands and an external
consumer that can sample each result in the stated window. The macro
has no stall or retry interface.

Supply energy integrates current at the VDD source through startup,
all launches and drain, then divides by 16. It excludes the external
drivers and any downstream sampling flop. The [TT trace](traces/tt.json)
uses a 5 ps maximum timestep. Half-supply crossings are interpolated,
and their reported precision does not bound solver error.

Local voltages exceed the supply rails. At TT, transistor terminals
on VDD span 1.644–1.829 V and ground spans −0.139 to 0.169 V.
Dynamic and precharge nodes span −0.192 to 1.995 V. These transients
do not establish safe voltage limits, continuous operation, yield or
a minimum launch period.

## Distinguish overlapping pulses from pending results

A result can still be high after the next addition starts, even if
every bit of that result has already risen. To test a stricter ordering,
subtract the last rise among four active TX rails of word `n+1` from
the first rise among three active result rails of word `n`. A positive
`before_first_old_output_ps` means all four next input pulses have
begun before any previous output pulse begins.

Every five-stage lead is negative. The minima are −123.44 ps at TT,
−64.20 ps at FF and −344.47 ps at SS. The eight-stage layout uses
`links=5`, adding three rows of four pulse relays and three more
traveling-clock taps between the half adder and high-bit logic.
The `old_arithmetic_high` list records which XOR, AND or majority rails
stay above half supply through the entire span of the next four TX
rises. Relay pulses are excluded.

The nine-row layout measures 85.56 × 49.30 µm, or 4,218.11 µm².
Its 73 cells occupy 3,335.70 µm². The 1,080 drawn transistors connect
through 500 extracted nets, 7,002 resistors and 9,041 capacitors.
The inter-signal coupling sums to 353.25 fF. Both DRC checks and the
same transistor and RC graph checks apply to this layout.

Across all 45 adjacent launch pairs at the three selected periods,
both the high-bit XOR and majority carry of the old word remain high
on their selected rails during the next launch. At
[TT](traces/eight_tt.json), all four incoming bits cross half supply
23.96–37.81 ps before the first old result bit. The
[extraction report](eight.json) includes
4,512 pulses at 424 receiving transistor gates. Their rise times differ
from the corresponding metal probes by 0.28–2.05 ps. The simulation
uses a 7 ps maximum timestep.

| Process | Interval (ps) | Minimum lead (ps) | Minimum overlap (ps) | Common Q window (ps) | Read (ps) | VDD energy per sum (pJ) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| TT | 915 | 23.96 | 162.98 | 1586.25–2277.4 | 1830 | 11.58 |
| FF | 608 | 11.56 | 99.83 | 1055–1501 | 1216 | 13.22 |
| SS | 2760 | 66.37 | 454.94 | 4758–6858 | 5520 | 8.44 |

In the [FF trace](traces/eight_ff.json), the 90% pulse windows across
all result bits and launches intersect for only 6 ps, from 903 to
909 ps after the root edge. This is close to the 4 ps maximum timestep.
Each receiver accepts its own pulse and holds a static level, giving a
446 ps sampled Q window. The dynamic and precharge nodes reach 2.178 V
with a 1.95 V supply.

In the [SS trace](traces/eight_ss.json), the later of the two old
arithmetic rises precedes the earliest next TX rise by as little as
6.90 ps. That estimate depends on interpolating crossings within the
18 ps maximum timestep. The earlier of the two old arithmetic rises
leads by at least 19.72 ps. Neither measurement establishes a timing
guarantee under local variation.

## Check whether the timing pulses reduce skew

At TT, repeat `3 + 1` four times with all 72 transmitter transistors
shifted toward faster switching, then repeat with the opposite shift.
The SPICE `delvto` changes are −50 mV and +50 mV for NMOS, with signs
reversed for PMOS. The rest of the devices keep their nominal models.
For each stage, compare the half-supply rise times in the two runs
for the same wire and launch, and take the largest absolute difference.

Repeat that pair of runs with the gate terminal of each logic assist
device tied to ground. There are 76 such devices in the five-stage
adder and 124 in the eight-stage adder. Both pairs keep the extracted
resistors, capacitors and clock circuit. Disconnecting the gate terminals
changes the intrinsic load seen by the timing pulses.

| Timing assistance | TX (ps) | Half adder (ps) | Relay 1 (ps) | Relay 2 (ps) | High XOR and carry stage (ps) | Outputs (ps) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Enabled](traces/on_early.json) | 15.56 | 14.43 | 10.65 | 8.27 | 7.42 | 6.38 |
| [Disabled](traces/off_early.json) | 15.41 | 17.78 | 17.64 | 17.78 | 17.79 | 18.26 |

The output difference also shrinks when measuring every data rise
relative to its local tap. With assistance, the largest difference in
relative timing falls from 16.13 ps at TX to 6.36 ps at the outputs.
Without assistance, it grows from 15.98 to 18.09 ps. All four runs
store the expected sum with a 4 ps maximum timestep. These paired runs
test a deterministic skew on one carry pattern. They give no probability
for local process variation.

### Eight-stage controls

The 915 ps runs use the same four launches with both threshold shifts.
The [timestep check](refine.py) repeats each 6 ps run at 2 ps. It
compares the circuit and stimulus text and saves all 114 labeled
signals for the finer runs. The 6 ps runs also monitor individual
transistor terminals.

| Assistance | Maximum step (ps) | TX difference (ps) | Output difference (ps) | 90% pulse test |
| --- | ---: | ---: | ---: | --- |
| On | 6 | 15.53 | 5.01 | Pass |
| On | 2 | 15.54 | 5.02 | Pass |
| Off | 6 | 15.42 | 17.94 | Fail |
| Off | 2 | 15.50 | 17.90 | Fail |

The [measurements](resolution.json) also allow each half-supply
crossing to fall anywhere between the two samples that bracket it.
With assistance and a 2 ps step, the largest input difference then
falls in 14–18 ps and the largest output difference in 4–8 ps. These
intervals account for sample spacing alone.

Without assistance, all four pulses on `r4_2t` fall below the 1.620 V
requirement at both threshold shifts and both resolutions. This relay
carries the high bit of A to the XOR and majority gates. Its first pulse
peaks at 1.572 V in the faster transmitter case and 1.570 V in the slower
case. The unassisted runs still store 4 at every read. Their timing
differences describe the rejected waveforms.

![Measured 2 ps relay waveforms at the faster transmitter setting](relay.svg)

## Multiply two unsigned two-bit operands

The [multiplier](mul2.py) accepts the same four input bits and writes
one four-bit product to `q3:q0`. Four AND gates form `A0·B0`, `A0·B1`,
`A1·B0` and `A1·B1`. A half adder combines the two middle terms. A
second half adder adds that carry to the high term. The two relay
stages separate the three arithmetic stages, and buffers keep the other
bits aligned. This is a single multiplier, distinct from the
[four-product tile](../tile/README.md).

The [layout](mul2.json) contains 54 cells totaling 2,397.30 µm² and
measures 92.92 × 32.98 µm, or 3,064.50 µm². It passes the same two
DRC decks and transistor graph checks as the adder. The extracted
circuit has 784 transistors, 366 nets, 5,433 resistors and 6,679
capacitors. Each of the four Q outputs drives 6 fF.

At [TT](traces/mul2_tt.json), all 16 operand pairs produce the expected
products at 680 ps intervals. The sampled Q window spans
1,192.5–1,672.5 ps around the 1,360 ps read. All four active product
rails overlap all four next partial products by at least 37.07 ps.
The first old output rises 94.83–112.60 ps before the last new TX rise,
so this arrangement falls short of the stricter ordering above.
The VDD source supplies 6.72 pJ per product over the burst. Monitored
dynamic and precharge nodes span −0.184 to 1.988 V.

## Reproduce the measurements

From `wave-physical`, install the [layout prerequisites](../layout/README.md)
and ngspice with KLU support. Run the cell setup once to build Magic and
prepare the rule decks. The simulation scripts use the pinned transistor
models and check their hashes.

```sh
bash surfing/layout/setup.sh
python3 -B surfing/macro/run.py
cmp build/surfing/macro/long/results.json surfing/macro/results.json
python3 -B surfing/macro/mul2.py
cmp build/surfing/macro/product/mul2.json surfing/macro/mul2.json
```

The full eight-stage run writes `results.json` and returns status 1
because both assist-off controls fail on `r4_2`. Check those two
messages and compare the report. To run only the three nominal
streams, add `--case tt --case ff --case ss`.

```sh
python3 -B surfing/macro/run.py --eight
cmp build/surfing/macro/eight/results.json surfing/macro/eight.json
```

After that full run, reproduce the 2 ps measurements and relay plot.
The JSON report lists the weak pulses separately from storage checks.

```sh
python3 -B surfing/macro/refine.py
cmp build/surfing/macro/eight/resolution.json surfing/macro/resolution.json
cmp build/surfing/macro/eight/relay.svg surfing/macro/relay.svg
```

The five-stage run writes `surfing_add2.gds`, the KLayout marker database,
the Magic scripts and logs, the checked circuit in `body.spice`, and
one SPICE deck, log and waveform per case under `build/surfing/macro/long`.
The eight-stage run uses `build/surfing/macro/eight/surfing_add2_8.gds`
and the multiplier uses `build/surfing/macro/product/surfing_mul2.gds`.
The `traces/` subdirectory holds every labeled crossing, including edges
outside the expected pulse windows. The JSON report records tool versions,
source hashes, the drawing script and extracted netlist hashes, and hashes
of each waveform payload and trace. Tool or solver changes can shift
timestamps and hashes.

Use `--case tt` for the 16 additions at TT or `--case smoke` for the
first four. A selected run writes `selected.json`. Pass `--reuse-layout`
to simulate again from the existing extraction or `--remeasure` to check
saved waveforms against their decks. Both modes check the drawing and
extraction scripts, DRC reports and extracted topology.

For a check of the saved evidence without a simulator or PDK, run
`python3 -B -m unittest discover -s surfing/macro`. It reconstructs
the drawings, checks source and trace hashes, decodes pulse order
and values, and recomputes the overlap and paired timing differences.
The analog swing checks require the raw waveforms.
