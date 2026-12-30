# Test routed surfing arithmetic

The [2×2 tile](#connect-four-local-dots) passes [29 consecutive launches](evidence/tile680_directed.json)
**680 ps apart** in the extracted SKY130 TT simulation.
All four ten-bit dot products read correctly 1,950 ± 20 ps after
each launch. The burst rate corresponds to 1.471 billion tile results
per second, or 5.882 billion four-product dots per second.
The test includes the shared input and clock wiring inside the tile.

[Rerouting](#change-the-route-with-placement-held-fixed) preserves
the 52,830.67 µm² of cells and padding footprints. At **660 ps** the
revised route passes [separate bursts of six, nine and ten words](#increase-the-period-to-660-ps)
at a fixed read of 1,940 ± 20 ps. At **640 ps**,
the rerouted tile passes the 29-word sequence and three shorter bursts.
A separate [nine-word test](../../../wave-eda/surfing/transfer/routed/guide640_extremes_observed.json)
rules out this setting. Gate 331 fails to reset and one read misses
its guard.

The [Tight generated cells](#generated-cells-with-routed-wires) compute
and store six consecutive dot products **640 ps apart** at SKY130 TT.
All ten stored bits agree with the reference three periods after each
launch. On all five handoffs, every new partial product rises before
the first previous result reaches a receiver. The [inset design](#routed-dot)
passes at 630 ps and fails a reset check at 620 ps. Both results include
extracted wire resistance and explicit inter-net coupling.

## Check a complete dot product

[The standalone circuit](dot.py) accepts 32 bits, computes four
unsigned 4 × 4 products and stores their ten-bit sum. Its 32 transmitters
each drive two pairs. It has one 12-tap chain and 274 assist inputs.
The [pulse and read checker](../compact_wire/measure.py) checks all
306 data pairs. With extracted wires it also checks 534 receiving
gate inputs and ten receiver input pairs. It intersects the valid
10% or 90% output bands over the six launches, searching for one
read delay that works for all ten bits and all six words. This
allows a fixed delayed sample when a two-cycle sample would be early.
The expected sums are 0, 900, 123, 552, 471 and 471.

### Routed dot

The [routed standalone dot](../compact_route/dot4_inset.json) uses
13,728.17 µm² of cells on 25,689.64 µm² of rows. It has
[754 loaded nets and 1,557 sink pins](evidence/dot_loads.json).
The largest loads are 12.88 fF on a transmitter wire, 27.46 fF
on a logic wire and 26.26 fF on a timing leaf. All runs in this table
use the same timing leaf assignments and extracted cells.
The NMOS widths of successive inverter pairs are 0.55, 0.55, 0.80,
0.95 and 1.15 µm, with 1.15 µm repeated through the last pair.
Each input transition is a 30 ps ramp centered 70 ps after the
corresponding clock edge.

Each extracted deck includes 2,097 signal resistors. The explicit
case includes 2,463.25 fF to ground plus 5,889 coupling capacitors
totaling 1,183.30 fF. Grounding each end instead gives 4,829.85 fF
in total. The 6 fF external output loads and circuit padding stay
in place. The wire model excludes transistor inputs, which the
layout-derived cell models already include.

| Wire model at TT | Period (ps) | Common Q band (ps) | Read tested at ±20 ps | Lowest completed data peak (V) | Highest reset trough (V) |
| --- | ---: | --- | ---: | ---: | ---: |
| [Estimated](evidence/dot720_nominal.json) | 720 | 1,622.5–1,927.5 | 1,780 | 1.821 | 0.002 |
| [Grounded coupling](evidence/dot720_rc.json) | 720 | 1,782.5–1,992.5 | 1,890 | 1.768 | 0.005 |
| [Explicit coupling](evidence/dot720_coupled.json) | 720 | 1,787.5–1,992.5 | 1,890 | 1.744 | 0.019 |
| [Grounded coupling](evidence/dot640_rc.json) | 640 | 1,777.5–1,912.5 | 1,840 | 1.757 | 0.122 |
| [Explicit coupling](evidence/dot640_coupled.json) | 640 | 1,777.5–1,912.5 | 1,840 | 1.763 | 0.130 |
| [Explicit coupling](evidence/dot630_coupled.json) | 630 | 1,777.5–1,902.5 | 1,840 | 1.763 | 0.167 |
| [Explicit coupling, reset fails](evidence/dot620_coupled.json) | 620 | 1,777.5–1,892.5 | 1,840 | 1.762 | 0.211 |

The common band is the intersection of sampled valid Q windows
relative to each launch. The ±20 ps test checks the tabulated delay
and both offsets. The read delay is fixed across the burst. The
guarded delays come from the measured windows, so they describe a
candidate capture phase. The input and capture registers outside
the circuit are excluded.

At 620 ps all ten held bits still read correctly. The last two words
each produce a one on pair 167. Both consuming gates and the driver
fail the requirement to return both rails below 0.18 V between them.
The worst trough reaches 0.211 V at `pin_xg196_bt` and its complement.
At 630 ps the worst trough passes by 12.74 mV. At 640 ps the margin
rises to 50.19 mV. The 630 ps result represents 1.587 billion dot
products per second for this burst. It leaves 97.45 ps of setup and
137.15 ps of hold at the launch inputs.

Reducing the maximum timestep to [2 ps](evidence/dot630_step2.json)
at 630 ps gives a 0.16674 V worst trough. The same 1,840 ps read
and both offsets pass. The smallest lead over the first old receiver
is 116.238 ps, compared with 116.911 ps at a 5 ps step.

The supply delivered 66.68 pJ per launch at 630 ps. This divides
the integrated VDD energy for the entire transient, including reset
and drain, by six launches. Ideal sources drive the boundary data,
clock and reset pins. Their energy is outside the VDD measurement.

### How many waves overlap?

In the 630 ps explicit case all 1,836 driver pulses, 3,204 gate
input pulses, 60 receiver input pulses, 1,644 assist pulses and
72 tap pulses pass. Each entry below compares rising 50% crossings.
The lead subtracts the last new TX pair's rise from the first old
result's rise at one of the ten receiver input pairs. A positive
lead means all new TX pairs have risen before any old result arrives
at its receiver. The product column counts how many new first-level
AND gates also rise before that first result.

| New word index | TX skew (ps) | TX lead (ps) | Products before first result / 64 | Old arithmetic outputs still high throughout new TX spread |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 50.393 | 118.232 | 63 | 57 |
| 2 | 55.044 | 116.911 | 64 | 59 |
| 3 | 50.858 | 118.272 | 64 | 53 |
| 4 | 52.908 | 116.925 | 63 | 55 |
| 5 | 53.128 | 118.914 | 64 | 53 |

On every handoff all 64 new products rise before the last of the ten
old results reaches storage. At least 36 old arithmetic gates stay
high throughout the new product rise spread. The traces use a 5 ps
maximum time step and linear crossing interpolation. Sub-picosecond
digits allow comparison with the recorded measurements.

### Process corners

Each check keeps the same inverter ladder, transistor geometry, 70 ps
data phase and coupled SPEF. The period and read delay change by corner.
The table gives fixed read centers that pass at both ±20 ps offsets.
Each simulation uses a single process corner throughout the die.
It does not model local mismatch.

| Corner | Period (ps) | Maximum step (ps) | Common Q band (ps) | Read center (ps) | Minimum TX lead (ps) |
| --- | ---: | ---: | --- | ---: | ---: |
| [FF, 1.95 V, −40 °C](evidence/dot460_ff.json) | 460 | 3 | 1,129.5–1,271.5 | 1,200 | 19.345 |
| [SS, 1.40 V, −40 °C](evidence/dot2160_ss.json) | 2,160 | 14 | 5,684–6,052 | 5,870 | 130.300 |

Shorter periods exercise the same failure at pair 167. At
[400 ps FF](evidence/dot400_ff.json) the worst trough is 0.367 V
against a 0.195 V limit. At [1,900 ps SS](evidence/dot1900_ss.json)
it is 0.312 V against 0.140 V. In the latter case the trace also
ends before receiver inputs 8 and 9 have returned low. A longer
record could resolve those final tails. The earlier inter-pulse
reset failure already rejects the burst.

### Replay the complete dot

From `wave-physical`, first prepare
[the standalone route](../compact_route/README.md) and the ngspice
models. Then run

```sh
python3 -B surfing/compact_rc/loads.py --route build/surfing/compact_route/dot4_inset
python3 -B surfing/compact_rc/dot.py dot720_nominal --nominal --period 720 --ladder 55 55 80 95 115
python3 -B surfing/compact_rc/dot.py dot720_rc --period 720 --ladder 55 55 80 95 115
python3 -B surfing/compact_rc/dot.py dot640_rc --period 640 --ladder 55 55 80 95 115
python3 -B surfing/compact_rc/dot.py dot630_step2 --coupled --period 630 --step 2 --ladder 55 55 80 95 115
for period in 720 640 630
do
  python3 -B surfing/compact_rc/dot.py "dot${period}_coupled" --coupled --period "$period" --ladder 55 55 80 95 115
done
python3 -B surfing/compact_rc/dot.py dot460_ff --coupled --corner ff --period 460 --ladder 55 55 80 95 115
python3 -B surfing/compact_rc/dot.py dot2160_ss --coupled --corner ss --period 2160 --ladder 55 55 80 95 115
# Expected reset failure, exit code 1
python3 -B surfing/compact_rc/dot.py dot620_coupled --coupled --period 620 --ladder 55 55 80 95 115
python3 -B surfing/compact_rc/dot.py dot400_ff --coupled --corner ff --period 400 --ladder 55 55 80 95 115
python3 -B surfing/compact_rc/dot.py dot1900_ss --coupled --corner ss --period 1900 --ladder 55 55 80 95 115
```

### Estimated wire controls

The controls use the [inset cells](../dense/inset.spice) and the
original leaf assignments, before the layout groups the loads.
At [640 ps](evidence/dot640_preview.json) all six sums are correct
at a delay of 1,765 ps, but pair 302 fails the sampled reset check.
Its best sampled trough between the second and third words is
0.1819 V with a maximum step of 5 ps. This sample alone cannot
resolve a possible shorter crossing between samples.

At [720 ps](evidence/dot720_preview.json), a faster ladder after the
first two pairs and a longer period pass all pulse and read checks.
The outputs are valid from 1,622.5 to 1,932.5 ps after the root edge.
The fixed 2.5-cycle read at 1,800 ps passes. Between 61 and 63
arithmetic outputs from the previous word remain high throughout each
new launch. These controls use estimated loads.

From `wave-physical`, the following commands generate the source and
run the controls. The 640 ps command returns 1 for the reset failure.

```sh
python3 -B surfing/compact_route/refine.py preview_dot4 --dot4 --inputs-only
seed=build/surfing/compact_route/preview_dot4_seed
python3 -B surfing/compact_rc/dot.py dot720_preview --route "$seed" --nominal --period 720 --ladder 55 55 80 95 115
python3 -B surfing/compact_rc/dot.py dot640_preview --route "$seed" --nominal --period 640 --ladder 55 55 70 80 95
```

## Check generated cell layouts

The [automatic flow](../compact_route/README.md#generate-the-cells-and-route-a-dot)
generates layouts and extracts each cell. These controls use generated
models for all 387 active instances, including launchers, timing gates
and receivers. The 28 intentional padding capacitors have reserved
footprints. The deck checks each generated model assignment against
the routed master list. The first tests use estimated signal wiring
and the initial leaf order, before timing groups are placed.

| Library | Cell area (µm²) | TT period (ps) | Common Q band (ps) | Read center (ps) | Minimum TX lead (ps) |
| --- | ---: | ---: | --- | ---: | ---: |
| [Auto](evidence/auto720_seed.json) | 15,905.25 | 720 | 1,712.5–1,972.5 | 1,840 | 18.513 |
| [Tight](evidence/tight720_seed.json) | 13,207.67 | 720 | 1,677.5–1,977.5 | 1,830 | 30.304 |

From `wave-physical`, use a fresh name for each trial to generate
just the input deck and run the corresponding control.

```sh
for profile in auto tight
do
  python3 -B surfing/compact_route/refine.py "preview_$profile" --dot4 --profile "$profile" --controls --inputs-only
  seed="build/surfing/compact_route/preview_${profile}_seed"
  python3 -B surfing/compact_rc/dot.py "${profile}720_seed" --route "$seed" --nominal --period 720
done
```

### Generated cells with routed wires

Each extracted dot connects 754 physical nets and 1,557 sink pins.
The [Auto wiring](evidence/auto_loads.json) reaches 33.58 fF on
transmitter `n49` and 37.19 fF on logic rail `n185`. The
[Tight wiring](evidence/tight_loads.json) reduces the two maxima to
13.22 and 16.28 fF. Its largest timing leaf reaches 33.00 fF, compared
with 27.31 fF for Auto. The layout groups assist loads before routing,
changing 187 leaf assignments for Auto and 163 for Tight.

The [720 ps Auto burst](evidence/auto720_coupled.json) passes with
2,141 signal resistors and 6,228 explicit coupling capacitors.
The layout uses 29,323.12 µm² of rows. All six sums read correctly
at 1,990 ± 20 ps inside the common interval from 1,907.5 to 2,077.5 ps.
The last new transmitter precedes the first old receiver by at least
49.0 ps. The weakest data peak reaches 1.714 V and the largest
inter-pulse trough is 0.047 V. At [640 ps](evidence/auto640_coupled.json)
pair 302 and both receiving pins fail to reset between the second
and third words. The pair reaches a trough of 0.269 V even though
the six held sums still match the reference.

The [720 ps Tight burst](evidence/tight720_coupled.json) passes
with 2,163 signal resistors and 6,936 explicit coupling capacitors
on 23,962.98 µm² of rows. All sums pass at 1,960 ± 20 ps, inside
the 1,852.5–2,062.5 ps common interval. The minimum TX lead is
48.212 ps. The weakest data peak is 1.749 V and the worst trough
is 0.033 V. OpenRCX reported a loop at `xrx4/clear`. All pins on
the extracted reset net remain connected. The burst checks initial
reset only, with the reset input low during all six launches.

At [640 ps on Tight](evidence/tight640_coupled.json), all sums pass
at 1,920 ± 20 ps, inside the common interval of 1,847.5–1,982.5 ps.
The worst data peak is 1.754 V and the largest trough is 0.046 V.
Launch setup and hold are at least 106.0 and 129.0 ps. Supply
energy averages 68.12 pJ per launch. The following leads compare
the latest new transmitter or AND pulse with the earliest previous
receiver input at 50% supply.

| New word | TX lead (ps) | Partial product lead (ps) | Old arithmetic outputs high throughout the new product rises |
| ---: | ---: | ---: | ---: |
| 1 | 129.494 | 26.366 | 51 |
| 2 | 135.773 | 47.893 | 57 |
| 3 | 143.876 | 46.694 | 47 |
| 4 | 149.096 | 44.069 | 49 |
| 5 | 159.105 | 55.163 | 53 |

The same Tight circuit passes a [600 ps burst](evidence/tight600_coupled.json)
with a 1,900 ± 20 ps read. The last new transmitter leads the first
old receiver by at least 169.922 ps. The lowest assist peak drops
to 1.64463 V at `f159`, leaving 24.63 mV above the required peak.
The 640 ps case leaves 75.24 mV there. The slower period also allows
the read to fall exactly three periods after launch.

| Tight corner | Period (ps) | Common Q band (ps) | Read center (ps) | Minimum TX lead (ps) | VDD energy per launch (pJ) |
| --- | ---: | --- | ---: | ---: | ---: |
| [FF, 1.95 V, −40 °C](evidence/tight460_ff.json) | 460 | 1,174.5–1,319.5 | 1,250 | 32.578 | 82.39 |
| [TT, 1.80 V, 25 °C](evidence/tight600_coupled.json) | 600 | 1,842.5–1,947.5 | 1,900 | 169.922 | 66.15 |
| [SS, 1.40 V, −40 °C](evidence/tight2160_ss.json) | 2,160 | 5,852–6,290 | 6,070 | 181.278 | 51.28 |

The process models and clock period change together. The test
retains the routed cells, SPEF, input words and 70 ps data phase.
Every tabulated read also passes at both ±20 ps offsets.

After preparing [the generated routes](../compact_route/README.md),
run these commands from `wave-physical`. The Auto 640 ps run
returns 1 for the pulse reset failure.

```sh
for profile in tight auto
do
  route="build/surfing/compact_route/dot4_$profile"
  python3 -B surfing/compact_rc/loads.py --route "$route"
  for period in 720 640
  do
    python3 -B surfing/compact_rc/dot.py "${profile}${period}_coupled" --route "$route" --coupled --period "$period"
  done
done
route=build/surfing/compact_route/dot4_tight
python3 -B surfing/compact_rc/dot.py tight600_coupled --route "$route" --coupled --period 600
python3 -B surfing/compact_rc/dot.py tight460_ff --route "$route" --coupled --period 460 --corner ff
python3 -B surfing/compact_rc/dot.py tight2160_ss --route "$route" --coupled --period 2160 --corner ss
```

## Connect four local dots

[The tile source](tile.py) connects the same pair of row vectors and
pair of column vectors to four independent dot paths. Each held input
bit drives the two transmitters that need it. Each transmitter drives
two true/false output pairs, preserving the original 256 data pairs
at the arithmetic inputs. One clock feeds eight input pins across
the four timing chains. One reset clears all 40 receivers.

The source checks every replicated cell type and its pin connections
against the standalone dot. For dot `(r, c)`, the input words are bits
`16*r` through `16*r+15` and `32+16*c` through `47+16*c`. Its 10-bit sum
starts at bit `10*(2*r+c)` of the shared output word. The checker uses
the [array reference](../../../wave-array/surfing/graph.py) to compare
all 40 stored bits at the same delay. It also checks the skew between
the two receiving pins of every changing input and all eight clock pins.

The [routed tile](../compact_route/cut2_tx2.json) uses four copies of
the Tight placement with their launch ends facing the center. Its
1,548 generated instances and 112 padding footprints occupy 52,830.67 µm²
on 108,253.82 µm² of rows. Routing the tile again gives [2,946 loaded
nets and 6,228 receiving pins](evidence/tile_loads.json). The deck
includes 8,815 wire resistors, 11,141.93 fF to ground and 28,367
explicit coupling capacitors totaling 5,992.61 fF. Each held output
retains its 6 fF external load.

At [680 ps](evidence/tile680_coupled.json) every pulse passes the
electrical checks. The burst contains 7,344 output-pair events,
12,816 logic input events, 240 receiver input events, 6,576 assist
pulses and 288 tap pulses. The weakest data and assist peaks reach
1.718 V and 1.676 V. The common read band extends from 1,892.5 to
2,007.5 ps after each launch. The fixed 1,950 ps read delay comes
from this window. A three-period sample would be 2,040 ps, too late.
VDD energy averages 278.30 pJ per tile launch.

The table compares 50% rising crossings at all 256 transmit pairs
of the new word and all 40 receiver input pairs of the previous word.
All 256 new products also rise before the last previous receiver input.

| New word | TX skew (ps) | TX lead over earliest receiver (ps) | Products before first receiver / 256 | Old arithmetic outputs high throughout new TX rises |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 63.499 | 72.797 | 200 | 233 |
| 2 | 63.124 | 74.557 | 241 | 226 |
| 3 | 68.342 | 76.091 | 235 | 220 |
| 4 | 91.299 | 40.752 | 202 | 214 |
| 5 | 89.555 | 54.295 | 236 | 215 |

At [640 ps](evidence/tile640_coupled.json) the six 40-bit words
read correctly at 1,920 ± 20 ps. The common Q band is 1,892.5–1,967.5 ps.
The test still fails at three monitored pairs. The fifth and sixth
launches both require a zero at three-input parity gate 574.
Its false rail `n574` bottoms out at 0.222 V between those pulses
on a 31.64 fF wire. Both gate inputs, `pin_xg612_cf` and
`pin_xg613_cf`, also exceed 0.18 V. The timing tree passes with
just 4.06 mV of margin at `f351`.

At [650 ps](evidence/tile650_coupled.json) the same 1,950 ± 20 ps
sample used in the 680 ps burst falls exactly three periods after
launch. All pulse checks pass and the common Q band extends from
1,892.5 to 1,977.5 ps. Gate 574's false rail reaches 0.17681 V,
leaving just 3.19 mV of reset margin. The lowest assist peak at
`f351` leaves 13.03 mV of margin. The pass applies to these six words.

The [targeted 650 ps sequence](../../../wave-eda/surfing/transfer/routed/tile650_neighbor_observed.json)
exposes the limit. Even though all 240 stored bits still match at
1,950 ± 20 ps, the trough on `n574` reaches 0.34281 V. Both receiving
inputs fail to reset too. The [nine-word 680 ps stress test](../../../wave-eda/surfing/transfer/routed/tile680_extremes_observed.json)
passes all checks with a trough of 0.177 V at the same gate. The
[stress procedure](../../../wave-eda/surfing/transfer/routed/stream.md)
selects different operands to test the two periods.

The [640 ps](evidence/tile640_witness.json) and
[680 ps](evidence/tile680_witness.json) samples show the last recovery
interval. At 680 ps, 15 sampled instants have both rails low.
Both bursts also show early excursions at `q8`, `q18`, `q28` and `q38`.
They peak at 0.189–0.230 V before 966 ps. The first receiver input
rises through half supply near 1,359 ps. The Q checks count all
half-supply transitions and enforce 10% or 90% levels at each read.
They do not require a continuous low level below 10% during startup.

At 680 ps the shared clock reaches eight input pins with at most 0.096 ps
of simulated skew at half supply. The two transmitters of a shared
operand bit differ by at most 1.691 ps across 164 changes. These
numbers assume ideal sources with prescribed ramps at the tile
boundary. The active driver network outside the tile is excluded.

From `wave-physical`, first prepare the
[Tight route](../compact_route/README.md). Then use the following
commands. The last command returns 1 for the 640 ps reset failure.

```sh
python3 -B surfing/compact_route/repeat.py cut2_tx2 --source dot4_tight
route=build/surfing/compact_route/cut2_tx2
python3 -B surfing/compact_rc/loads.py --route "$route"
python3 -B surfing/compact_rc/dot.py tile680_coupled --route "$route" --coupled --period 680
python3 -B surfing/compact_rc/dot.py tile650_coupled --route "$route" --coupled --period 650
python3 -B surfing/compact_rc/dot.py tile640_coupled --route "$route" --coupled --period 640
```

### Change the route with placement held fixed

The [revised route guides](../compact_repairs/README.md) keep the
same clock assignments and device placements. Both layouts start
from identical circuit, LEF and placement files. The [revised wire
loads](evidence/guide_loads.json) lower `n574` from 31.64 to 11.93 fF,
`n332` from 36.20 to 11.77 fF and `n180` from 32.30 to 17.27 fF.
The largest timing leaf load is 41.95 fF. The new model includes
8,827 wire resistors, 11,124.47 fF to ground and 28,193 explicit
coupling capacitors totaling 5,945.95 fF.

The [revised 640 ps burst](evidence/guide640_coupled.json) passes all
pulse checks. The common Q band spans 1,882.5–1,967.5 ps. Every bit
reads correctly at 1,900, 1,920 and 1,940 ps. The minimum data peak is
1.745 V and the highest inter-pulse trough is 0.056 V. The weakest
assist at `f1034` reaches 1.6312 V, just 11.2 mV above the 90% threshold.
The eight clock inputs differ by at most 0.109 ps and the shared D
inputs by 1.789 ps with ideal boundary drivers. VDD energy averages
271.34 pJ per tile launch including startup and the final read interval.

![The higher rail of pair 574 falls to 0.019 V at 640 ps with the revised route, versus 0.222 V before the change.](recovery.svg)

The [revised trace](evidence/guide640_witness.json) has 25 samples
with both rails of gate 574 below 0.18 V between the repeated zeros.
The higher rail reaches a minimum of 0.01862 V. Early startup peaks
on `q8`, `q17`, `q28` and `q38` reach 0.180–0.229 V around 925 ps,
before the first receiver input rises through half supply at 1,358 ps.

On each handoff, all 256 new partial products rise through half supply
before any previous result reaches a receiver. The two leads compare
the last new edge with the first of the 40 previous receiver edges.
The final column counts arithmetic outputs that stay high from the first
new partial product rise through the last. It excludes relay gates.

| New word | TX lead (ps) | Product lead (ps) | Old arithmetic outputs high |
| ---: | ---: | ---: | ---: |
| 1 | 113.269 | 6.799 | 179 |
| 2 | 114.892 | 12.960 | 156 |
| 3 | 120.958 | 15.262 | 157 |
| 4 | 110.156 | 8.605 | 137 |
| 5 | 122.908 | 21.076 | 160 |

After preparing [the revised layout](../compact_repairs/README.md),
use the same input burst in `wave-physical`.

```sh
route=build/surfing/compact_route/cut2_guide
python3 -B surfing/compact_rc/loads.py --route "$route"
python3 -B surfing/compact_rc/dot.py guide640_coupled --route "$route" --coupled --period 640
python3 -B surfing/compact_rc/witness.py guide640_coupled
```

The last command extracts the recovery samples from a matching trace.
Substitute `tile640_coupled` or `tile680_coupled` for the original
route. The `plot` option renders the archived samples as SVG.

### Recheck a fixed read with new words

[The directed test](holdout.py) reconstructs the passing deck by hash
and keeps its read delay and ±20 ps offsets. It changes only the input
waveforms, clock count and stop time. The `fixed_capture` field records
bad-bit counts at all three sample times. A later working read window
does not rescue a missed fixed read.

The first five words of the [array sequence](../../../wave-array/surfing/patterns.py)
are the same as in the initial burst. The `heldout` test starts at the
sixth word and uses six new operands. The `directed` test uses all 29
words without restarting the circuit. These input sets are deterministic.
Coverage counts the ideal input tuples of the 968 arithmetic gates,
including the relays. The 29 words select 5,064 of 5,136 tuples.
Seven extra words in `complement` select the missing 72. The union
covers every local Boolean input pattern. It leaves many transitions
between patterns and combinations across gates untested.

At 680 ps the original route passes the [six unseen words](evidence/tile680_heldout.json)
and the [seven additional words](evidence/tile680_complement.json).
The common bands are 1,897.5–2,012.5 ps and 1,897.5–2,007.5 ps
respectively. All 520 stored bits pass at each of 1,930, 1,950 and
1,970 ps. The separate midpoint search in `guarded_read_ps` suggests
1,960 ps for the unseen words. The fixed test keeps the original 1,950 ps.

In the [continuous 29-word run](evidence/tile680_directed.json) all
35,496 driver events pass. All 1,160 stored bits read correctly at
1,930, 1,950 and 1,970 ps. The common band spans 1,897.5–2,007.5 ps.
Over 28 handoffs, every new transmitter leads the first old receiver
by at least 40.752 ps. Of 7,168 new partial products, 6,354 rise before
the first old receiver and all rise before the last. At least 210 old
arithmetic outputs remain high throughout each new transmitter rise
span. Supply energy averages 277.30 pJ per launch. The 29 words and
the separate seven-word run together exercise all 5,136 local input
tuples. The seven words are a separate burst with their own reset.

At 640 ps the revised route passes the [six unseen words](evidence/guide640_heldout.json)
at 1,920 ± 20 ps. The minimum lead over the previous earliest receiver
is 113.409 ps at the transmitters and 5.835 ps at the partial products.
The lowest assist peak is 1.6414 V and the highest data trough is
0.03393 V. The second six-word burst changes the input patterns and
starts with a fresh reset.

The [seven additional words](evidence/guide640_complement.json) pass
with the same read. All 280 bits are correct at each sample. The worst
data trough is 0.03747 V. The weakest timing peak is 1.63744 V at
`f1034`. The latest valid bit on the second launch, `q8`, settles just
2.5 ps before the early sample. That is less than the maximum 5 ps
simulation step.

The revised route also passes [all 29 consecutive words](evidence/guide640_directed.json).
All 1,160 bits read correctly at each sample. The last transmitter leads
the previous earliest receiver by at least 110.156 ps. All 7,168 new
partial products cross half supply before that receiver. The smallest
interpolated lead is 3.539 ps, below the maximum 5 ps step. The worst
residual across all data drivers and receiving pins is 0.05595 V.

The [read comparison](evidence/guide640_phase.json) keeps the original
three-cycle read and also checks centers 10 and 20 ps later. Setup is the
time from the latest valid Q to the early sample. Hold is the time from
the late sample to the end of the valid interval. Both margins already
exclude the 20 ps guards. They measure sampled Q levels with no capture
flop. Each row also checks all 40 bits at the center and both offsets.

| Revised route at TT640 | Common Q band (ps) | Setup / hold at 1,920 (ps) | At 1,930 (ps) | At 1,940 (ps) | Latest valid / earliest loss |
| --- | --- | ---: | ---: | ---: | --- |
| Initial six | 1,882.5–1,967.5 | 17.5 / 27.5 | 27.5 / 17.5 | 37.5 / 7.5 | `q18` / `q30` |
| Six unseen | 1,892.5–1,975.0 | 7.5 / 35.0 | 17.5 / 25.0 | 27.5 / 15.0 | `q8` / `q30` |
| Seven additional | 1,897.5–1,972.5 | 2.5 / 32.5 | 12.5 / 22.5 | 22.5 / 12.5 | `q8` / `q30` |
| Continuous 29 | 1,892.5–1,967.5 | 7.5 / 27.5 | 17.5 / 17.5 | 27.5 / 7.5 | `q8` / `q30` |

### Check the stress case that fails at 640 ps

The [nine-word stress burst](../../../wave-eda/surfing/transfer/routed/guide640_extremes_observed.json)
on the revised route narrows the sampled Q band to 1,912.5–1,962.5 ps.
The early sample at 1,900 ps misses `q18` on the third launch.
[Sampling at 1,910 ps](../../../wave-eda/surfing/transfer/routed/guide640_midpoint.json)
misses that same bit. Moving the center to 1,940 ps fixes the read.
All 360 bits are then correct across the three sample times.
The final recovery at `n331`
still leaves 0.22170 V. The driver and two receiving inputs fail
the 0.180 V limit at either read setting.

### Increase the period to 660 ps

The [six-word control](evidence/guide660_coupled.json) keeps the
same revised SPEF, generated devices, +70 ps data phase and 5 ps
maximum step. The common Q band is 1,887.5–1,987.5 ps. All 7,344
driver pulses pass, with a minimum data peak of 1.745 V and a worst
recovery of 0.03936 V across drivers and receiving pins. The last
transmitter of the new word leads the earliest preceding receiver
by at least 90.729 ps. Of 1,280 new partial products, 1,258 rise
before that receiver. VDD energy averages 274.80 pJ per launch.

The [same nine stress words](../../../wave-eda/surfing/transfer/routed/guide660_extremes_observed.json)
that failed at 640 ps now pass. The worst driver residual at `n331`
falls to 0.13219 V. All 360 stored bits read correctly at 1,940,
1,950 and 1,960 ps including the ±20 ps guard samples. The sampled
Q band narrows to 1,912.5–1,982.5 ps, so an exact three-period read
at 1,980 ps would have only 2.5 ps of hold.

The [ten-word burst](evidence/guide660_extended.json) starts with the
same seven complementary words tested at 640 and 680 ps. Three inputs
with only bit 61, 62 or 63 set follow without a reset. Each forces all
256 partial products low. The [segment checks](evidence/segments.json)
show that the first 280 and final 120 bits read correctly at all three
primary samples. At the first repeated zero, `n331` falls to 0.163259 V
and spends only three samples below 0.180 V. The worst residual across
all drivers and loads is 0.16343 V at the B inputs of gate 379, leaving
16.57 mV of margin. Across nine handoffs the last transmitter leads
the previous earliest receiver by at least 92.578 ps. Of 2,304 new
partial products, 2,281 precede that receiver and all precede the last
receiver. These bursts leave the full 29-word sequence untested at 660 ps.

The [fixed read checks](evidence/guide660_phase.json) retain 1,940 ps
as the primary delay. At this read the initial burst leaves 32.5 ps
of setup and 27.5 ps of hold beyond the guards. The nine stress words
leave 7.5 ps of setup and 22.5 ps of hold. The ten-word burst spans
1,902.5–1,987.5 ps and leaves 17.5 ps of setup and 27.5 ps of hold.

### Reproduce the fixed reads

After preparing both coupled routes, run from `wave-physical`.

```sh
python3 -B surfing/compact_rc/holdout.py tile680_heldout --reference tile680_coupled --center 1950
python3 -B surfing/compact_rc/holdout.py tile680_directed --reference tile680_coupled --center 1950 --mode directed
python3 -B surfing/compact_rc/holdout.py tile680_complement --reference tile680_coupled --center 1950 --mode complement
python3 -B surfing/compact_rc/holdout.py guide640_heldout --reference guide640_coupled --center 1920
python3 -B surfing/compact_rc/holdout.py guide640_complement --reference guide640_coupled --center 1920 --mode complement
python3 -B surfing/compact_rc/holdout.py guide640_directed --reference guide640_coupled --center 1920 --mode directed
python3 -B surfing/compact_rc/phase.py guide640_coupled guide640_heldout guide640_complement guide640_directed
route=build/surfing/compact_route/cut2_guide
python3 -B surfing/compact_rc/dot.py guide660_coupled --route "$route" --coupled --period 660
python3 -B surfing/compact_rc/holdout.py guide660_extended --reference guide660_coupled --center 1940 --mode extended
python3 -B surfing/compact_rc/phase.py guide660_coupled guide660_extended --centers 1940 1950 1960
python3 -B surfing/compact_rc/segments.py tile680_complement guide640_complement guide660_extended
```

[The phase check](phase.py) verifies the archived deck and sample
hashes before rereading each raw trace. To generate fresh evidence
from your own build, use `--archive` on the corresponding `dot.py` and
`holdout.py` runs. This replaces the matching files in `evidence/`.

## Test compact adders

The [compact 2×2 tile](../compact/design.py) feeds three partial products
into each second-level full adder. The majority gate produces the carry,
and three-input parity produces the sum. This test follows two such
paths from the static data inputs through the launch pulse, AND gates
and first full adders. It keeps their physical pulse shapers and assist
trees in the same ngspice transient.

At **480 ps**, both paths pass with the estimated wires. Routed
capacitances expose weak launch rails and missing sum and carry pulses.
A **920 ps** period and pin-compatible sizing restore both paths with
the routed resistances and capacitances intact. The [heaviest transmitter](#check-the-heaviest-transmitter)
needs a separate check. The two paths end before the receiver bank and
cannot establish a working tile rate.

## Compare the same two paths

Each run sends the same sequence of six words through the same
placement. Each pair or pin that fails during the burst counts once.
A driver can fail even when the consuming gate recovers the
correct bit. A pulse must peak at or above 1.62 V. A complete
reset requires both rails below 0.18 V between pulses.

| Wire and device case | Period (ps) | Failed drivers / 58 | Failed inputs / 24 | Failed assists / 22 | Weakest completed data peak (V) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Reference](evidence/ideal.json) | 480 | 0 | Shared nodes | 0 | 1.836 |
| [Routed](evidence/rc.json) | 480 | 32 | 13 | 8 | 0.919 |
| [Routed, wider TX4](evidence/fast.json) | 480 | 21 | 9 | 10 | 1.079 |
| [Routed, slower TX4 reset](evidence/slow.json) | 740 | 32 | 8 | 0 | 1.670 |
| [Reference, slower TX4 reset](evidence/reset_control.json) | 920 | 0 | Shared nodes | 0 | 1.815 |
| [Routed, slower TX4 reset](evidence/reset.json) | 920 | 0 | 0 | 0 | 1.672 |
| [Extra output inverters on fixed wires](evidence/assisted.json) | 720 | 0 | 0 | 0 | 1.665 |

The 480 ps routed case drops `n237` from 1.841 V to 0.920 V on the
first word. The wire to both AND inputs carries 46.26 fF. At input
`pin_xg363_bf`, the peak is 0.919 V. The common high time of the two
inputs to gate 363 shrinks from 232.8 to 47.6 ps. Carry 595 produces
five of six pulses. Sum 596 produces just three, all zeros. Its
assist peaks at 1.325 V on the first word.

The 740 ps case produces all 24 terminal pulses in order, but weak
reset causes 31 transmitter pairs to miss the 10% return and one to
lose a pulse. At 920 ps, the highest inter-pulse trough falls from
0.881 V to 0.010 V. The smallest input overlap reaches 431.6 ps and
the weakest assist reaches 1.787 V. The 920 ps case keeps the
59,076.66 µm² cell footprint of the routed tile. Its external stimulus
changes 70 ps after the root edge, compared with 100 ps in the 740 ps
case.

The 720 ps case models an extra 1.15 µm inverter on each TX output
above 25 fF and a 2.30 µm inverter instead above 40 fF. Extending this
rule to all 512 TX rails adds 96 small and four large inverters,
1,011 µm² of cells. It reuses the original external wires and omits
new internal connections. The footprint and routing of these wider
transmitters still need validation.

## Check the heaviest transmitter

A second cut follows carry/sum pairs 591/592, 595/596 and 619/620.
These adders include inputs from transmitters driving `t249`,
`n237` and `n142`. This cut keeps 90 active cells, 194 loads,
87 driver pairs, 36 input pairs and 33 assist pins.

With a 1.20 µm TX4 output and 0.42 µm NAND reset devices,
[the 920 ps trial](evidence/heavy.json) fails only on `t249` and
the corresponding input `pin_xg378_bt`. The latter peaks at 1.595 V
on a 54.66 fF wire. [Changing only the fourth ladder inverter](evidence/heavy_clk.json)
from 0.50 to 1.30 µm loads `b*_neg1`, which ends the launch pulse.
The lowest peak reaches 1.646 V, but the last two repeated ones
leave a 0.242 V trough at that input. [An intermediate 0.95 µm inverter](evidence/heavy95.json)
gives a 1.626 V peak and a 0.184 V trough, still above the reset limit.

With the 1.30 µm inverter, [940 ps](evidence/heavy940.json) brings
the trough down to 0.147 V and passes the test. At
[960 ps](evidence/heavy960.json) the trough drops to 0.086 V.
All 522 driver events pass. The lowest data peak is 1.646 V and
the weakest assist reaches 1.773 V. The static data inputs have at
least 95.026 ps of setup and 424.351 ps of hold across 43 changes.
These cases keep the ladder from the slower reset trial and
the 70 ps data phase, changing only the fourth inverter as indicated.
The [720 ps extra inverter trial](evidence/heavyassist.json) also
passes all three adders with a minimum data peak of 1.660 V.
At [640 ps](evidence/heavy640.json) it still passes the six words,
but the lowest peak at `pin_xg595_af` is only 1.62188 V. The
1.88 mV margin excludes any effect of added wires, switching
neighbors or process variation.

The [largest logic and timing loads](evidence/stress.json) occur
outside this three-adder cut. A full adder at 574/575 and a half
adder at 594/593 exercise both at 960 ps with the same transmitter
and ladder. All 222 data events pass. The 44.45 fF logic wire
`t331` reaches 1.769 V and the 52.99 fF leaf `p1_2_l2` delivers
1.691 V at `f575`.
With [extra inverters at 640 ps](evidence/stress640.json), `t331`
delivers only 1.610 V to `pin_xg594_at`, and `f575` peaks at
1.593 V. Those failures rule out applying the earlier 640 ps
result to the whole tile. [At 720 ps](evidence/stress720.json)
the same cut passes, with a minimum data peak of 1.670 V and
a minimum assist peak of 1.663 V.

## Select the paths

The [deck builder](deck.py) ranks all 76 second-level adder pairs using
the placement, before reading the wire capacitances. For each pair it
measures the bounding-box half-perimeter of each data connection in µm.
The box encloses the centers of the driver and all its consumers.
Complementary rails share the same set of cells and count once in this
ranking. The score is the longest span among the six multiplier inputs,
three products and two outputs. The sum of spans breaks ties.

On `cut2_short`, the two extremes are carry/sum 562/563 at 70.84 µm and
595/596 at 126.48 µm. The cut keeps 57 active cells and 127 direct
loads, including three padding capacitors. Its 12 active transmitters
each have four pairs of output devices sharing the same NAND stages.
All four pairs remain connected, and each rail drives both of its
original AND inputs. At the cut boundary, each receiving device stays
on the wire. Other unconnected inputs of that load are grounded and
its outputs have no downstream load. This changes neighboring switching.

## Devices and checks

All adder cuts use SKY130 TT transistor models, 1.8 V at 25 °C,
a maximum step of 5 ps, and layout-derived logic, transmitters,
inverters and pulse shapers. The [stronger parity keeper](../dense/strong.spice)
uses the same LEF as the routed [short AND design](../dense/short.lef).
The table lists NMOS widths in µm. Ladder entries give one width
per consecutive inverter pair. The last value repeats. The cuts
include up to five pairs. Each TX4 output inverter uses twice its
NMOS width for the PMOS.

| Case | TX4 output | TX4 NAND reset PMOS | Ladder | D offset (ps) |
| --- | ---: | ---: | --- | ---: |
| Reference and routed at 480 | 0.95 | 1.15 | 0.80, 0.80, 1.15 | 70 |
| Wider TX4 at 480 | 1.15 | 1.15 | 0.70, 0.70, 0.80, 0.80, 0.95 | 70 |
| Slower reset at 740 and 920 | 1.15 | 0.42 | 0.50, 0.50, 0.70, 0.80, 0.95 | 100, 70 |
| Extra output inverters at 720 | 1.15 | 1.15 | 0.55, 0.55, 0.70, 0.80, 0.95 | 100 |

The [reference](evidence/ideal.json) launches six words 480 ps apart.
Each changing static input ramps for 30 ps centered 70 ps after the
root edge. The [checker](measure.py) verifies the ordered polarities,
90% peaks, and return of both rails below 10% between pulses. It also
checks each monitored timing pin, maps driver events within half a
period of their local assist, and measures each changed input's 10–90%
ramp against the adjacent 10% launch edges. For the routed case it
repeats the pulse checks on the physical gate input pins.

The reference passes 348 data events across 58 driver pairs and 132
timing events at 22 pins. The smallest launch hold and setup margins
are 94.414 and 96.894 ps across 28 input changes. The weakest timing
peak is 1.669 V on `f562`. During the fourth through sixth words,
gate 562 produces zero carry and gate 563 produces one sum. Gates
595 and 596 produce one carry and zero sum.

## Wire accounting

The [wire report](loads.py) compares the original schematic load with
the total capacitance of each physical net. Both halves of a nominal π
section contribute to its driver. A shared wire contributes once,
regardless of how many input pins it reaches. The path resistance
statistics count each receiving pin separately.

The [2,926 loaded wires](evidence/loads.json) reach 6,084 consumer pins.
Each transmitter wire connects two input transistors or transistor
networks. The capacitances below exclude pin devices and padding.

| Net class | Nets | Reference median (fF) | Routed median (fF) | Routed p95 (fF) | Routed max (fF) |
| --- | ---: | ---: | ---: | ---: | ---: |
| TX4 rails | 512 | 1.00 | 17.26 | 31.32 | 54.66 |
| Logic rails | 1,936 | 1.00 | 5.40 | 16.33 | 44.45 |
| Ladder | 108 | 1.00 | 3.02 | 4.65 | 5.06 |
| Tap | 48 | 1.00 | 1.34 | 3.41 | 4.06 |
| Branch | 60 | 7.41 | 25.55 | 42.16 | 56.40 |
| Leaf | 156 | 10.90 | 17.81 | 39.97 | 52.99 |

The [SPEF translator](../extracted/network.py) removes estimated wire
capacitors and resistors, retains explicit padding and uses transistor
input devices for pin loads. The routed deck keeps the distributed
resistors. Each coupling capacitor contributes one grounded load at
each endpoint, so this experiment omits neighbor-dependent switching.
Supply and ground are ideal. The circuit uses the extracted internal
capacitances of each drawn cell.

## Reproduce

From `wave-physical`, prepare the [compact route](../compact_route/README.md)
and [ngspice models](../README.md#reproduce). Use a fresh build directory
for each simulation. The commands below write under
`build/surfing/compact_rc/`. Each case keeps `run.sp`, `run.log`,
`trace.raw`, `edges.json` and `results.json`. Use `--measure-only`
to repeat the checks against an existing deck and trace.

```sh
python3 -B surfing/compact_wire/tx.py --width 1150 --reset 1150
python3 -B surfing/compact_wire/tx.py --width 1150 --reset 420
python3 -B surfing/compact_wire/tx.py --width 1200 --reset 420
python3 -B surfing/compact_rc/cases.py
python3 -B -m unittest discover -s surfing/compact_rc
```

[The case list](cases.py) records the exact parameters, including
the extra inverter thresholds and the heavy cut. To run only the two
480 ps controls, use `python3 -B surfing/compact_rc/cases.py ideal rc`.
The script records expected electrical failures in the verdict and
stops on a simulator or input error.
