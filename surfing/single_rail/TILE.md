# Route a shared-input 2×2 single-rail tile

One launch multiplies a 2×4 matrix by a 4×2 matrix of unsigned 4-bit
elements. The [tile mapper](tile_map.py) connects four
[lean two-bank dots](BALANCED.md#routed-results) to 64 operand pins
and four common pulse roots. Each row feeds both columns and each
column feeds both rows. One read returns all four 10-bit sums.

## Pack the operands and results

The [vector generator](tile_vectors.py) packs the input as
`{col1, col0, row1, row0}` from most to least significant bits.
Each 16-bit vector holds four lanes, with lane 0 in bits 3:0.
The physical inputs `rows0` through `rows31` carry the low half of
the word. `cols0` through `cols31` carry the high half.

For row `r` and column `c`, multiply corresponding lanes and add the
four products. The largest sum is 4 × 15 × 15 = 900. The result occupies
`sums[10*(2*r + c) +: 10]` in the [RTL reference](../../../wave-array/rtl/tiledcompact.sv).

| Dot | Row bits | Column bits | Result bits |
| --- | --- | --- | --- |
| (0, 0) | 15:0 | 15:0 | 9:0 |
| (0, 1) | 15:0 | 31:16 | 19:10 |
| (1, 0) | 31:16 | 15:0 | 29:20 |
| (1, 1) | 31:16 | 31:16 | 39:30 |

The first fresh word `0xc30c6ba0004097e2` gives 271, 153, 40 and 0
in table order. The packed result is `0x000282650f`.

## Routed results

The [routed tile](evidence/tile.json) passed all 128 sums across 32
launches at TT. It accepts a new word every 1,850 ps. For launch `k`,
the receiver reads all 40 bits 3,856.962 ps later, 156.962 ps after
launch `k+2`. That gives 0.54054 Gtiles/s or 2.16216 Gdots/s.

| Burst | Launches | Correct sums | Minimum D margin (ps) | Minimum read margin (ps) |
| --- | ---: | ---: | ---: | ---: |
| Training | 8 | 32 | 95.574 | 308.961 |
| Fresh | 12 | 48 | 112.001 | 308.957 |
| Challenge | 6 | 24 | 123.699 | 308.962 |
| Holdout | 6 | 24 | 84.494 | 308.962 |

The holdout left 54.494 ps beyond the required 30 ps D guard.
Across all four bursts the read had at least 308.962 ps of valid data
before it and 308.957 ps after it.

The [tile layout](evidence/tile_lean2.tar.xz) contains 952 ordinary
logic gates, 64 delay cells, 104 [pulse relays](pulse_cell/README.md)
and 48 clock buffers. Each bank has one FAST root (`phase0` or
`phase1`) and one evaluation root (`eval0` or `eval1`). The four
dots retain their local buffer trees. Bank 0 evaluates 64 internal
signals and bank 1 drives the 40 output bits.

OpenROAD routed all 1,236 signal nets with zero routing and antenna
violations. The [transient deck](tile_spice.py) uses the tile's coupled
SPEF, including the shared input and control wires. It contains 4,408
wire resistors, 5,019 ground capacitors and 7,224 coupling capacitors.
Each output drives another 6 fF.

## Compare with four independent dots

The surfing chart shows the [measured tile](../../../wave-lab/build/pareto.html#surfing/p15_tile_tt)
and the [P15 projection](../../../wave-lab/build/pareto.html#surfing/P15).
P15 scales the [single-dot measurements](evidence/optimized.json) to
four independent copies at the same interval. Each dot has 32 operand
pins and four control roots. The shared layout routes 64 operand pins
and four control roots for the entire tile.

| Metric | Shared tile, measured | Four P15 dots, projected |
| --- | ---: | ---: |
| Launch interval (ps) | 1,850 | 1,480 |
| Read delay (ps) | 3,856.962 | 3,238.690 |
| Gtiles/s | 0.54054 | 0.67568 |
| Cell area (µm²) | 9,283.904 | 9,283.904 |
| Core area (µm²) | 20,169.344 | 18,893.120 |
| Gtiles/s/mm² of cells | 58.22 | 72.78 |
| Gtiles/s/mm² of core | 26.80 | 35.76 |
| Occupied power (mW) | 16.516558 | 19.028616 |
| Occupied energy (pJ/tile) | 30.555632 | 28.162348 |

The tile retains the same cell count and uses 6.75% more core area.
Its interval is 25% longer, so it delivers 20% fewer tiles per second.
Cell area excludes fillers and taps. Core area includes empty sites.
The projection omits wiring between copies and any shared input or
control distribution.

Power and energy cover nine complete launch periods after the first
read in the 12-word fresh burst. They include the local pulse trees
and exclude the ideal input and control sources and external receiver.
Only dot (0, 0) sees the original P15 operands in order. The other
three dots see different combinations of rows and columns. The
projection assumes the same activity in every copy, so the energy
difference also reflects the workload and launch interval.

## Check the arithmetic

The [tile proof](tile_verify.py) treats the reference registers and all
104 relays as wires. Yosys and ABC proved equivalence to
`tiledcompact_wave` on all 40 outputs for every 64-bit operand word.
The [compact proof](../../../wave-array/formal/compact.py) checks the
weights of the partial products in each sum. The [dot proof](compact.py)
compares the four unsigned products and their sum against
[`dot4.sv`](../../../wave-array/rtl/dot4.sv). The tile script also traces
each sum to its row and column and checks the mapped gates against the
Python reference on 133 directed and 10,000 random inputs with seed 15.

The [CAE bench](../../../wave-array/surfing/single_rail/tile_tb.sv)
passed 10,160 consecutive launches on VCS Y-2026.03_Full64. It compares
the settled mapped outputs with [`tiled_pipe`](../../../wave-array/rtl/tiled.sv)
and the [generated sums](../../../wave-array/surfing/single_rail/prepare.py).
The bench delays each mapped result by two cycles to compare launch
`k` at edge `k+2`. The inputs cover the 32 burst words, 128 walking
ones and zeros and 10,000 random words with seed 15. Both arithmetic
checks use `X = D` for each relay. The transient checks pulse timing.

## Read all four sums together

Each burst starts with its first operand word already stable. Later
input changes cross half supply at launch. The ideal sources use 30 ps
data edges and 40 ps control edges. The [runner](tile_run.py) simulates
the whole tile at SKY130 HD TT, 1.8 V and 25 °C with a 5 ps maximum
step. The [device models](../reference/README.md) use estimated junction
geometry for ordinary cells and extracted devices for the relays.

The [checker](tile_check.py) follows every launch at each relay's D, E,
FAST and X pins. D must stay at the expected level throughout local E
and for 30 ps on either side. FAST must lead and trail E by at least
20 ps at half supply. The [pulse checks](pulse_check.py) count crossings
at 10%, 50% and 90% of supply, verify the expected high pulses and
require reset before the next FAST pulse.

The eight training launches set a single read delay at the center of the
common window across all 40 remote output pins. The 12 fresh, six
challenge and six holdout launches use that same delay and pulse
schedule. Each bit must be within 10% of its expected rail with at
least 20 ps of margin on either side of the read. The receiver must
sample the pulses before reset. The tests cover these bursts at TT.
Arbitrary operand transitions, other corners, jitter and the timing of
a physical pulse generator and receiver remain unverified.

## Choose the pulse schedule

OpenSTA estimated a 2,357 ps minimum period for a 190 ps E pulse,
85 ps FAST lead and 30 ps data guard. The [static estimate](pulse_schedule.py)
uses the routed SPEF and estimated D, E and FAST loads of 1.4, 1.4
and 3.4 fF. The transient measures the actual transitions in each burst.

The initial 1,720 ps training run returned all 32 sums correctly at
3,381.521 ps after launch. It failed two D checks on launch 7, counting
from zero. At `d0_l0_236` and `d3_l0_236`, D reached the expected high
level 15.354 and 36.142 ps after the local E rising edge crossed 10%
of supply. The setup margins were −15.354 and −36.142 ps. With the
30 ps guard, the later input missed its deadline by 66.142 ps.

The [fitter](tile_fit.py) rejects D misses with `--fit`. With `--repair`
it can use the interval where D holds the expected level around the
middle of E. Both inputs had settled by then. The repair uses training
and any available fresh and challenge traces. It reserves the holdout
for replay. A candidate must pass the full guard checks on all four bursts.

The training-only repair estimates a 1,657 ps minimum. At a target
of 1,850 ps it places the E rises at 1,673 and 2,846 ps after launch.
The passing manual schedule at the same period moves them to 1,703
and 3,053 ps. The later first evaluation gives the shared input paths
more time. The wider spacing between evaluations accounts for the
longer paths from the first bank to the second in the tile layout.

| Bank | FAST rise (ps) | FAST width (ps) | E rise (ps) | E width (ps) |
| --- | ---: | ---: | ---: | ---: |
| Internal | 1,618 | 1,507 | 1,703 | 190 |
| Output | 2,968 | 965 | 3,053 | 190 |

Offsets are relative to each launch at the four pulse roots.

## Reproduce the tile

Run from `wave-physical` with the [single-rail prerequisites](README.md#reproduce-the-dot).
Use a fresh directory for each build. To rebuild the mapping and route,
run the following commands in order.

```sh
w=$(mktemp -d)
python3 -B -m surfing.single_rail.tile_map "$w/tile"
python3 -B -m surfing.single_rail.route "$w/tile" --util 0.46 --threads 4
```

To use the measured layout, extract the archive into a fresh directory
instead of routing.

```sh
w=$(mktemp -d)
mkdir "$w/tile"
tar -xJf surfing/single_rail/evidence/tile_lean2.tar.xz -C "$w/tile"
```

For either layout, prove the routed mapping and calculate the static
period estimate. The proof writes `summary.json` and the ABC logs under
`$w/proof`.

```sh
python3 -B -m surfing.single_rail.tile_verify "$w/tile/route" "$w/proof"
python3 -B -m surfing.single_rail "$w/tile" "$w/estimate" --plan-only \
    --eval-width 190 --advance 85 > "$w/tile/static.json"
```

With [CAE access](../../../wave-lab/README.md#run-vcs-on-cae), run the
settled arithmetic bench. The launcher prints the run directory under
`wave-array/build/vcs/`.

```sh
../wave-lab/scripts/cae.sh wave-surfing-single-rail "$w/tile"
```

## Replay the archived schedule

Use the extracted tile archive for replay. The offline check verifies
the [saved report](evidence/tile.json) against the route, RTL, arithmetic
checks and burst summaries. The runner requires the original route,
applies the saved phase offsets and checks that training reproduces the
recorded read delay before testing the other bursts.

```sh
python3 -B -m surfing.single_rail.tile_evidence --check
python3 -B -m surfing.single_rail.tile_run "$w/tile" "$w/trial" --replay
python3 -B -m surfing.single_rail.tile_run "$w/tile" "$w/trial" --replay --measure-only
```

The trial writes `schedule.json` and `results.json`. Each burst keeps its
deck, trace and measurements in its own directory. The last command
rebuilds the decks, checks the input hashes and compares the new
measurements with the saved reports.

## Test a different schedule

To reproduce the initial timing failure on the saved route, run the
training burst. It returns status 1. Check the two D diagnostics in
`$w/cal/training/results.json` before trying a new schedule.

```sh
python3 -B -m surfing.single_rail.tile_run "$w/tile" "$w/cal" --roles training
```

For a new route, use `--fit "$w/cal/training"` after clean training or
`--repair "$w/cal"` after a D miss. Pass `--period` in ps to choose a
target above the fit's minimum. The following command tests the
automatic repair at 1,850 ps on the saved route.

```sh
python3 -B -m surfing.single_rail.tile_run "$w/tile" "$w/repair" \
    --repair "$w/cal" --period 1850
```

To remeasure the repair, run

```sh
python3 -B -m surfing.single_rail.tile_run "$w/tile" "$w/repair" --measure-only
```

To remeasure just the initial training run, use `"$w/cal"` and add
`--roles training`.
