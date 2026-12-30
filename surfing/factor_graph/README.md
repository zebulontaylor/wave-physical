# Sharing traveling pulses across a four-product reduction

The [four-product dot](candidates.json) accepts two held 16-bit operands. It
multiplies corresponding unsigned nibbles and stores the ten-bit sum in
ten asynchronous receivers. Its 32 local transmitters each drive two
pairs of rails. The [2×2 version](tile.py) takes two rows and two columns
of four nibbles each. It shares the 64 held inputs and root clock among
four copies and returns four ten-bit sums in row-major order.

The smallest dot tested here occupies **10,049.64 µm²** including
transmitters and receivers. It uses folded arithmetic cells and
25 relays. With nominal wire loads it passes the [standard](evidence/folded680.json)
and [carry](evidence/foldedcarry.json) bursts at 680 ps spacing,
using one read delay of 1,790 ±20 ps. The [four-dot assembly](evidence/foldedtile.json)
passes the standard burst at the same period and delay.
With loads estimated from the optimized dot placement, both dot
bursts pass at 720 ps spacing and a read delay of 1,960 ±20 ps.
The folded timing estimates exclude coupling and detailed routing.

The [routed balanced dot](evidence/balancedrc.json) occupies 11,696.22 µm²
of cells. It stores the standard burst at 1,900 ±20 ps with the same
680 ps spacing but fails the [carry burst](evidence/balancedcarryrc.json).
Both models use layout-extracted devices.

## Schedule and arithmetic

The [strict schedule](../../../wave-array/surfing/schedule/README.md)
requires 58 relays per dot with six half adders and receivers at most
two levels early. The [scheduler](plan.py) allows adjacent gates to
share a timing pulse or consume a signal from two taps earlier. These
edges change the electrical timing assumptions. They keep the same
[dual-rail circuits](../autocell/README.md) and limit fanout to two.

The [search](search.py) considers the earliest available inputs in each
column of equal weight. Every even column uses one half adder. For each
possible position of that half adder it records how many relays the
column needs and when each carry is available in the next column.
Only the least expensive prefix for each carry sequence survives.
The objective is relay count within this family. Wire lengths, pulse
widths and the shapes of the assist trees are outside this optimization.

For eleven gates of arithmetic depth and nine data taps, the search
tries 21 choices of two nonadjacent shared steps. Products fill the
first tap. Sharing the second and third steps would exceed a tap's
64-load capacity. The lowest count is 12 relays with a direct connection
allowed across a two-tap gap. The selected graph keeps all intermediate
relays along paths that span three or more taps. This raises the minimum
to 15. Five further relays delay bits 0, 1 and 2 by two, two and one taps,
respectively. This preserves overlap between launches and the earliest
old result in the nominal burst.

The balanced graph assigns taps `1 2 3 4 5 6 7 7 8 8 9` to the eleven
arithmetic steps. Four connections stay on the same tap, 428 advance
one tap and 64 advance two. The [integer checker](plan.py) replaces each
matched parity/carry pair by its inputs at the parity weight. A full
adder uses `xor3 + 2 × majority = a + b + c`. A half adder uses
`xor + 2 × and = a + b`. Each replacement requires both outputs at
the proper relative weights and identical source pins. After removing
identity relays, the remaining terms must be exactly the 64 products
with weights `2**(i+j)`, summing to at most 900. The tile checker
repeats this proof for each 10-bit group against the corresponding
row and column. This certifies settled arithmetic. Pulse timing needs a
separate check.

## Cell area

| Per dot | Logic including relays | Timing | TX2 and receivers | Pads | Total µm² |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Tight cut2](../compact_route/dot4_tight.json) | 9,674.28 | 1,328.77 | 1,841.77 | 362.85 | 13,207.67 |
| Same cells without pad proxies | 9,674.28 | 1,328.77 | 1,841.77 | 0 | 12,844.82 |
| Balanced and guard | 8,723.37 | 1,131.08 | 1,841.77 | 0 | 11,696.22 |
| Repaired with five added relays | 8,848.49 | 1,143.60 | 1,841.77 | 0 | 11,833.85 |
| [Folded cut2 without pad proxies](../compact_route/folded/dot4_folded.json) | 7,807.49 | 1,328.77 | 1,841.77 | 0 | 10,978.03 |
| Same repair with [folded cells](../cell_shrink/README.md) | 7,064.28 | 1,143.60 | 1,841.77 | 0 | 10,049.64 |

The [inventory](circuit.py) computes site counts from the generated
LEFs. The balanced dot contains 204 data cells including
20 relays, 88 timing cells, 32 transmitters and ten receivers. This saves
8.94% against the unpadded control and 11.44% against the padded control.
Four copies occupy 46,784.8704 µm² of cell footprints. The folded
version with 25 relays needs 40,198.5536 µm² for four dots. Both exclude
routing gaps, input storage, capture flops and their clock network.

Holding the folded library fixed, removing 33 relays saves 743.2128 µm²
per dot. The shorter timing chain saves a further 185.1776 µm². The
combined area reduction from unpadded folded cut2 is 8.46%.

The [balanced dot route](route.json) places the 334 masters on 26 rows of
319 sites, or 20,754.9056 µm² at 56.35% utilization. OpenROAD reports
zero detailed routing violations and the supply clearance check passes.
The router connected 663 nets using 25,215.38 µm of wire on met2–met5.
The mean extracted load is 6.42 fF per launch rail and 6.21 fF per
logic rail. Both exceed the nominal 1 fF internal load. This block
uses abstract pin shapes. Router checks do not cover foundry DRC,
device-level LVS or voltage drop.

## Read and reset checks

Each trial drives six launches through the [connected ngspice
bench](../compact_rc/README.md). The measured 10/90% voltage bands must
contain a common read and both offsets of ±20 ps. A valid voltage on Q
cannot excuse an incomplete or incorrect data pulse. At each gate the
[checker](run.py) also measures two intervals at half supply. The current
inputs must share some high time, and the last old input must fall before
the first new one rises. These checks include inputs from gates sharing
one timing pulse. They describe only the simulated transitions.

The nominal deck uses 1 fF on internal data rails and 3 fF at a
receiver. The timing trees use a 25 µm met4 and 10 µm met2 model for
each branch and leaf connection. The traveling pulse resets each gate.
The held D ramps last 30 ps and are centered 70 ps after each root edge.
All receivers drive 6 fF. The TT checks use 1.8 V at 25 °C with a 5 ps
maximum step. The table reports the smallest lead of all new TX pairs
over the earliest previous receiver input. A negative number means one
of those previous result pulses arrived before the last new TX pair.

| Nominal dot | Period (ps) | TX lead (ps) | Result |
| --- | ---: | ---: | --- |
| [early](evidence/early640.json) | 640 | — | Two missing receiver pulses |
| [fold9](evidence/fold9680.json) | 680 | −90.707 | Correct Q values but relay 263 misses reset |
| [tail](evidence/tail680.json) and [carry](evidence/tailcarry.json) | 680 | −90.031 | Both pass at 1,670 ±20 ps |
| [late](evidence/late680.json) | 680 | +26.893 | Correct burst with only 0.555 ps between inputs, below one maximum timestep |
| [balanced](evidence/balanced680.json) | 680 | +19.586 | Passes at 1,720 ±20 ps |
| [balanced carry](evidence/balancedcarry.json) | 680 | +20.440 | Bit 8 misses a full swing and the common read window disappears |
| [guard](evidence/guard680.json) | 680 | +20.347 | Passes at 1,720 ±20 ps |
| [guard carry](evidence/guardcarry.json) | 680 | +21.181 | Passes at the same read delay |

The first burst produces 0, 900, 123, 552, 471 and 471. The carry check
uses 0, 900, 511, 512, 511 and 512. Each transition between 511 and 512
flips all ten result bits. On the tile this stress targets row 0 and
column 1 while changing the remaining operands too.

The `late`, `balanced` and `guard` settings use the same arithmetic and timing layout
abstracts. Changing five inverter pairs from `balanced` to `guard` delays
the end of the timing pulse at the final XOR. On the carry burst the
weakest completed data peak rises from 1.049 V to 1.807 V. The minimum
gap between successive input groups falls from 60.567 ps to 21.873 ps.
At the four gates with an input on the same tap, the smallest observed
gap on either `guard` burst is 54.367 ps.

Across both bursts, at least 62 older arithmetic gates stayed high
through each new TX rise interval and at least ten more had yet to fire.
All new TX pairs precede the earliest old receiver input. Some new
partial products arrive as much as 67.455 ps later than that receiver
input. The shared Q band across the two bursts is 1,657.5–1,882.5 ps.
The common read was selected from simulated traces. It does not include
a sampling flop or bound untested words, corners or supply variation.

The [nominal 2×2 burst](evidence/guardtile.json) also passes at the fixed
1,720 ±20 ps delay. The common Q band for all 40 receivers spans
1,667.5–1,882.5 ps. All 256 new TX pairs arrive at least 19.994 ps
before the earliest previous receiver input. Across 4,896 gate input
groups the smallest overlap is 120.534 ps and the smallest gap is
21.873 ps. At gates sharing an assist with a source, the smallest gap
is 64.296 ps. This run uses ideal clock and D sources shared by all
four dots. It omits the distribution wiring between quadrants.

## Routed dot

The [routed network](route.json) includes 1,978 resistors, 2,556
ground capacitors and 6,298 inter-net capacitors. The simulation also
checks 496 input pairs at the receiving logic pins and ten at the
receivers. Each assist drives the loads assigned by the placement.

With the original [balanced masters](evidence/balancedrc.json), all
six standard launches pass at 680 ps. The common Q band spans
1,777.5–2,032.5 ps. All new TX pairs arrive at least 100.030 ps
before the earliest old receiver input. The smallest input gap
is 32.461 ps overall and 77.991 ps at gates with a same-tap source.
The smallest overlap is 155.121 ps. The weakest data pulse reaches
1.752 V and the highest reset trough is 0.056 V.

The [balanced carry burst](evidence/balancedcarryrc.json) fails at the
same period. Pair 178 misses a transition and three receivers miss
pulses. The weakest completed pulse at receiver 6 reaches only 1.058 V.
No read phase works for all six words.

The [guard carry test](evidence/guardcarryrc.json) reuses this route
with the five matched inverter pairs changed. Pair 178 stays high
through repeated zeros and pair 260 fails to reset below 0.18 V.
At the last compressor, inputs from adjacent words coexist for
20.533 ps at half supply. The bit 8 receiver sees a peak of only
0.900 V and the common read window is empty.

In the [phase variant](evidence/phasecarryrc.json) the slower middle
inverters extend the evaluation time. At a 760 ps period all ten bits
read correctly on the carry burst at 2,060 ±20 ps. This also fails.
Inputs from different launches overlap by 58.802 ps at gate 264.
The worst reset trough on its output is 0.846 V, above the 0.18 V limit.

The `repaired` variant inserts five relays to address these timings.
Numbers refer to the original graph before inserting any relays.
One relay delays partial product 121 at the input to majority gate 178.
Three others delay early inputs 235, 246 and 247 in the carry chain.
An extra relay on 239 delays the signal feeding 260. The [folded
variant](candidates.json) applies the same changes with a smaller
arithmetic library. These variants require new routing because their
cell placements and loads differ.

## Folded arithmetic

At 680 ps with nominal wire loads, the [carry burst](evidence/foldedcarry.json)
gives a read center of 1,790 ps. The [standard burst](evidence/folded680.json)
passes at that delay and both offsets too. The intersection of the
two common Q bands spans 1,682.5–1,892.5 ps. The smallest input gap
is 36.403 ps, rising to 91.459 ps at gates with a same-tap source.
The smallest lead over the earliest old receiver input is 26.289 ps.

The [nominal folded tile](evidence/foldedtile.json) has 1,360 cells.
All 40 held bits read correctly at 1,790 ±20 ps. The common Q band
is 1,685.5–1,892.5 ps. All 256 new TX pairs precede the earliest
previous receiver input by at least 20.531 ps. At least 255 older
arithmetic gates stayed high throughout the new launches and at
least 40 were still waiting to fire. The smallest gap over 5,016
gate input groups is 36.403 ps. This uses nominal wires with shared
ideal sources, before inter-quadrant distribution.

## Folded placement estimates

The optimized placement uses 24 rows of 295 sites, or 17,716.992 µm²
at 56.72% utilization. This is 240.2304 µm² more row area than
the compacted folded cut2 dot. The [680 ps carry test](evidence/foldedplacecarry.json)
using the estimated wire loads gives correct samples at 1,940 ±20 ps
but fails two pulse checks. The input at gate 198 stays above 0.275 V
between pulses. Old and new inputs overlap for 11.207 ps at the final
compressor.

At 720 ps, both the [carry burst](evidence/foldedplace720carry.json)
and the [standard burst](evidence/foldedplace720.json) pass on this
136 µm placement. Their common Q band spans 1,852.5–2,057.5 ps.
The 1,960 ps center selected from the carry burst and both ±20 ps
offsets also pass on the standard burst. All new TX pairs precede
the first old receiver input by at least 66.006 ps. The minimum
gate input gap is 12.211 ps, increasing to 57.498 ps at gates with
a same-tap source. The weakest data peak is 1.794 V and the worst
reset trough is 0.012 V.

The [row compactor](../pack_rows/place.py) fits the same cells into a
128 µm square. This is the smallest whole-micrometer square that fits
the cells at or below the folded cut2 placement's 62.82% utilization.
The 23 rows of 278 sites occupy 16,000.3456 µm² at 62.81%. The
placement checks cover site boundaries, overlaps and legal row
orientations. They leave power clearance and routability untested.

![Placement of 340 cells with the timing spine at center and receivers at left](folded128.svg)

## Reproduce

Use Python 3.10 or later from `wave-physical`. The offline checks
recompute the schedule, integer identities, master inventory and
nominal SPICE hashes. With the balanced route present, the tests also
compare the wire predictions from the placement commands and the
placed DEF. The search prints the three lowest relay counts
for each set of constraints, including ties.

```sh
python3 -B -m unittest discover -s surfing/factor_graph
python3 -B -m surfing.factor_graph.search
python3 -B -m surfing.factor_graph.circuit | cmp - surfing/factor_graph/candidates.json
```

For [ngspice](../README.md#reproduce), use a fresh destination per
transient. Each run writes `run.sp`, `run.log`, `trace.raw` and
`results.json`. A failed check exits 1 after saving the measurements.
Pass `--measure-only` to repeat the checks against a matching trace.
The evidence command reads that trace and prints the compact report.

```sh
work=$(mktemp -d)
python3 -B -m surfing.factor_graph.run guard "$work/dot" --read 1720
python3 -B -m surfing.factor_graph.run guard "$work/stress" --carry --read 1720
python3 -B -m surfing.factor_graph.evidence guard "$work/stress" --carry --read 1720
python3 -B -m surfing.factor_graph.run guard "$work/nominal_tile" --tile --read 1720
python3 -B -m surfing.factor_graph.run folded "$work/folded_stress" --carry
python3 -B -m surfing.factor_graph.run folded "$work/folded" --read 1790
python3 -B -m surfing.factor_graph.run folded "$work/folded_tile" --tile --read 1790
```

For a fresh dot layout, configure [OpenROAD](../../route/README.md).
The two placement passes use the central fixed spine and the
[rail-span optimizer](../compact_route/README.md). The pruned,
unpadded trees can have just one branch on a shaper, so placement
skips the two-branch pairing pass. The final audit replays the
optimized placement and pulse assignments and checks the master
footprints, supply clearance and extracted nets.

```sh
dot=build/surfing/compact_route/factor_balanced
python3 -B -m surfing.factor_graph.physical balanced "$dot" --place-only
python3 -B -m surfing.factor_graph.run balanced "$work/estimate" --route "${dot}_seed" --placed
python3 -B -m surfing.factor_graph.physical balanced "$dot" --resume
python3 -B -m surfing.factor_graph.run balanced "$work/coupled" --route "$dot"
# Each carry run below reproduces a failure and exits 1.
python3 -B -m surfing.factor_graph.run balanced "$work/stress_rc" --carry --read 1900 --route "$dot"
python3 -B -m surfing.factor_graph.run guard "$work/guard_rc" --carry --route "$dot" --rebind
python3 -B -m surfing.factor_graph.run phase "$work/phase_rc" --carry --period 760 --route "$dot" --rebind
```

The seed uses [placement-based RC estimates](../pre_rc/estimate.py).
To estimate the optimized placement while detailed routing is pending,
pass `--repacked --route "$dot"` after `inputs.json` appears. The
predictor reads the new coordinates and pulse groups, checks the
placement script against the seed rows, fixed spine and ports, and
uses grounded capacitances. It omits inter-net coupling.
The final run uses explicit inter-net coupling from the routed SPEF.
To test a drive substitution, select `guard` with `--route "$dot" --rebind`.
The checker requires the same instances and connections and identical
LEF geometry for each replaced inverter. The result names all substituted
masters. This test reuses the wires of the original layout.

For folded cells, start a fresh layout and run the [floorplan drawing](floorplan.py)
from the optimized Tcl and seed placement. The run with `--repacked`
uses the 136 µm core. To test the smaller placement, add
`--edge-nm 128000`. Both use [grounded estimates](../pre_rc/README.md).

```sh
folded=build/surfing/compact_route/factor_folded
python3 -B -m surfing.factor_graph.physical folded "$folded"
python3 -B -m surfing.factor_graph.floorplan "$folded" | cmp - surfing/factor_graph/folded128.svg
python3 -B -m surfing.factor_graph.run folded "$work/estimated_carry" --period 720 --route "$folded" --repacked --carry
python3 -B -m surfing.factor_graph.run folded "$work/estimated" --period 720 --route "$folded" --repacked --read 1960
# Expected pulse-check failure at 680 ps
python3 -B -m surfing.factor_graph.run folded "$work/placed_carry" --route "$folded" --repacked --carry
```

Combining `--tile --repacked` takes an optimized dot directory and
estimates all wires for four mirrored copies, including shared inputs
and clock. This placement has 2,626 loaded nets and eight clock sinks.
The tile results above use the nominal model.

To build the four-dot tile, give the [replicator](repeat.py) a routed
dot and a new output path. It mirrors alternate rows and columns and
routes all nets again. Use `--inputs-only` to inspect the generated
layout and SPICE deck before routing.

```sh
tile=build/surfing/compact_route/factor_tile
python3 -B -m surfing.factor_graph.repeat "$dot" "$tile"
python3 -B -m surfing.factor_graph.run balanced "$work/tile" --tile --route "$tile"
```
