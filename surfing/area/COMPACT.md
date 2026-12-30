# Reducing area on the 2×2 tile

For the routed tile with local transmitters and the 1 ps pipeline
frontier, see [Local TX2](#local-tx2). The shared-transmitter study
below uses the earlier fixed-period controls.

The [inset layout](../dense/inset.lef) uses **51,809.69 µm²** of cells
including balancing loads. The common register and clock allowance brings
this to **54,030.57 µm²**, 66.2% below the [shared-transmitter baseline](ROUTES.md).
This sums drawn footprints and allowances. The [1,580-cell placement](../compact_route/README.md)
uses the wider `short` geometry with 59,076.66 µm² of cells on 108,253.82 µm²
of rows. The narrower layouts need separate routing and timing checks.

## Where the area goes

All columns are µm². Arithmetic includes both rails. Timing includes
every inverter, shaper and distribution driver. All totals include the
same 64 transmitters, 40 receiver latches, 104 HD flops and 15 local clock
cells, together 9,347.72 µm². The [original estimates](compact.json)
and [smaller layouts](dense.json) give exact counts and widths.

| Circuit | Arithmetic | Relays | Timing | Padding | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Shared transmitters | 87,924 | 45,804 | 10,380 | 6,216 | 159,672 |
| Three-input XOR with keepers | 69,547 | 23,382 | 8,368 | 5,445 | 116,090 |
| Pruned timing tree | 69,547 | 23,382 | 5,165 | 1,431 | 108,873 |
| Pruned with static relays | 69,547 | 13,153 | 5,165 | 1,431 | 98,643 |
| Pruned with timing reset | 40,078 | 11,691 | 5,165 | 1,431 | 67,714 |
| Single-device relay inputs | 40,078 | 10,230 | 5,165 | 1,431 | 66,252 |
| Short AND false path | 37,276 | 10,230 | 5,165 | 1,431 | 63,450 |
| Short AND and earlier outputs | 37,276 | 8,128 | 5,065 | 1,481 | 61,298 |
| Joined diffusion | 33,592 | 6,967 | 5,065 | 1,481 | 56,453 |
| Inset contacts | 31,750 | 6,386 | 5,065 | 1,481 | 54,031 |
| Inset with restored output relays (`tail3`) | 31,750 | 6,827 | 5,065 | 1,441 | 54,431 |

The [fused graph](../compact/design.py) replaces pairs of XORs with
216 parity gates. Arithmetic falls from 952 to 736 gates, and relays from
572 to 292. Pruning removes 256 distribution inverters. Static relays and
timing reset are separate alternatives on that same pruned graph.

The largest remaining saving comes from [resetting both rails from the
timing pulse](../lean/rail.spice). This drops the three feedback inverters
and reset transistor on each rail, saving 14,392 devices across 1,028
gates. The [smaller drawings](../dense/primary.json) occupy 41,160 µm²
less than the original pruned implementation. Simplifying the
[relay](../dense/single.json) and [AND](../dense/short.json) evaluation
paths saves another 4,264 µm². Earlier latching of selected sums removes
60 relays and eight tree inverters, increasing padding by 50.05 µm².

The [strong](../dense/strong.json) profile increases the parity reset PMOS
width from 0.8 to 1.2 µm in the same footprint. It shares its schematic
with [joined](../dense/joined.json) and [inset](../dense/inset.json).
Each of the 736 arithmetic cells and 232 relays saves two sites with
joined diffusion and one more site with inset contacts. Together these
changes save 7,266.97 µm². The three designs still use 18,064 schematic
MOS devices and 18,592 drawn fingers. Their internal capacitances differ.

The [`tail3` variant](../lean/relays.py) delays bits 0, 1 and 2 of each
result by two, one and one stages respectively. Its 16 additional relays
cost 440.42 µm². The 116 balancing loads shrink to 1,966.35 fF, saving
40.04 µm² and bringing the held-input total to 52,210.07 µm².
[Changing 96 timing inverters](../trim/chain.py) from 1.15 to 0.95 µm
NMOS width preserves each 1.84 × 5.44 µm footprint.

## Throughput per cell area

For the same four results per launch, equal throughput per area means
equal period times cell area. At 480 ps the [six-stage pipeline](../../pareto/route/pipe6.json)
sets a 67,765.83 µm² budget and the [two-stage pipeline](../../pareto/route/pipe2d.json)
sets 54,905 µm². Their routed TT runs used [1,400 ps](../../pareto/gate/results/pareto_pipe6_tt.json)
and [2,400 ps](../../pareto/gate/results/pareto_pipe2d_tt.json).
The inset candidate needs periods at or below 602.02 ps and 487.77 ps
respectively to match them. At 480 ps it has 874.43 µm² of margin against
the two-stage budget. This comparison assumes a correct result every
period. It does not establish a launch rate or common capture window.

With the wider short layout, removing all terminal relays still leaves
[148 internal relays](../../../wave-array/surfing/schedule/README.md)
and 58,244.61 µm² in the [area sweep](dense.json). Moving outputs earlier
can also shorten or eliminate the common read window.

The [counter](dense.py) matches extracted devices and connections to the
selected schematic before multiplying LEF dimensions by the SPICE counts.
Check the included cell hashes as well as the deck hash when comparing
measurements. The timing reset changes the tap load. The [pad allowance](README.md#capacitance-and-routing)
prices the capacitors in each deck and assumes no additional resizing.
Whitespace, extra wire drivers, clock generation and calibration are excluded.

## Compare boundary choices

The [boundary counter](interface.py) charges one alternative at a time.
All keep the same 40 output flops and 15-cell local clock allowance.

| Launch hardware | Boundary (µm²) | Inset total (µm²) |
| --- | ---: | ---: |
| 64 input flops | 2,220.88 | 54,030.57 |
| Input flops plus [four delay and driver pairs](../sync/registered.py) | 2,290.95 | 54,100.64 |
| [64 input latches and 12 clock buffers](../compact/launch.py) | 1,990.66 | 53,800.35 |

The latch deck groups eight inputs per clock buffer and buffers four spine
roots. These launch cells occupy 1,051.01 µm². The receiver flops and clock
allowance add 939.65 µm² outside that deck. The 70.07 µm² in the second
row prices explicit delay and drive cells. A 70 ps stimulus shift describes
input timing and incurs no such cell cost on its own.

The [staggered readout](../readout/connected.py) for `cut2_inset` adds
112 clock inverters to the latch and output-flop option. Its 2,832.72 µm²
of explicit boundary cells and 138.88 µm² clock reserve bring the total
to 54,781.29 µm². That leaves 123.71 µm² against the 480 ps two-stage
budget. This estimate treats the readout wire loads as routing capacitance
and assumes no extra delay cells.

## Local TX2

The [registered 2×2 tile](../registered_route/tile_reg.json) passed a
[six-word TT test](../readout/REGISTERED.md) at **624 ps**. Four sums
per launch give **6.41 billion sums/s** during the burst. All 240 bits
read correctly at a fixed delay of 2,656 ps. Capture margins were 76.463 ps
for setup and 8.241 ps for hold. The [640 ps test](../readout/registered-tile-640.json)
missed the 38 ps hold requirement on bits 0, 10, 20 and 30 by up to
19.632 ps. Shortening the period moved capture earlier relative to the
next input. The test also moved the input change 8 ps later.

The [placed DEF](registered_def.json) and routed inventory agree on
1,984 cells. The [324 boundary cells](../readout/reg_tile.py) add
**5,014.81 µm²** to the [held-input tile](../compact_route/cut2_tx2.json).
This covers storage (64 input latches and 40 output flops, 1,761.69 µm²),
data drivers (2,482.38 µm²) and clocks (770.74 µm²). It replaces the
2,220.88 µm² register allowance. The bench applies an ideal clock at the
tile port. The [upstream driver study](../root_drive/README.md) prices
external devices separately.

The held-input tile passed two coupled 680 ps bursts
([original](../compact_rc/evidence/tile680_coupled.json),
[held out](../compact_rc/evidence/tile680_heldout.json)). The
[650 ps neighbor test](../../../wave-eda/surfing/transfer/routed/tile650_neighbor_observed.json)
left `n574` at 0.343 V during reset. On the [guide repair](../compact_repairs/cut2_guide.json),
the [640 ps stress test](../../../wave-eda/surfing/transfer/routed/guide640_extremes_observed.json)
left `n331` at 0.222 V. Both exceed the 0.18 V limit. The
[comparison](folded.json) excludes both periods for those layouts.

### Compare area at the same scope

All areas are µm². The [pipeline DEF count](pipeline_def.json) includes
functional cells and antenna diodes, excluding fillers and well taps.
Surfing includes local body contacts and, on the original TX2 layout,
1,451.39 µm² of synthetic capacitor pads. It excludes full-block fill,
implant completion and any antenna fixes.

| Circuit | Occupied cells | Placement rows | Die |
| --- | ---: | ---: | ---: |
| [Pipe2d at 2,385 ps](../../pareto/gate/results/pareto_pipe2d_floor.json) | 10,980.53 | 67,039.30 | 78,400.00 |
| [Pipe8 at 1,360 ps](../../pareto/gate/results/pareto_pipe8_edge.json) | 26,018.70 | 67,039.30 | 78,400.00 |
| Held inputs and receiver latches | 52,830.67 | 108,253.82 | 123,791.39 |
| Held tile plus 104-flop allowance | 55,051.55 | — | — |
| Registered tile at 624 ps | 57,845.48 | 113,666.52 | 129,533.41 |

At four sums per launch, relative throughput density equals the
control's area times its period divided by the corresponding tile area
times 624 ps. A value above one favors the registered tile.

| Control | Throughput ratio | Per occupied area | Per row area | Per die area |
| --- | ---: | ---: | ---: | ---: |
| Pipe2d | 3.822× | 0.7255× | 2.2542× | 2.3133× |
| Pipe8 | 2.179× | 0.9803× | 1.2854× | 1.3191× |

Both pipeline runs reserve the same 280 µm square die. Pipe2d fills
16.4% of its rows and pipe8 fills 38.8%. The row and die ratios reflect
those floorplans. They cannot establish which design is denser after
packing each optimally. Timing coverage also differs. Each pipeline
passed 10,000 gate-level words. The transistor test used six launches
and three drain clocks at one corner.

At 624 ps, matching pipe8 requires **1,138.05 µm²** of savings.
Matching pipe2d requires **15,876.62 µm²**. At unchanged area the
[break-even periods](folded.json) are 611.72 ps and 452.73 ps,
respectively. Other periods in the [budget sweep](powered.json) are
targets for this footprint.

| Period (ps) | Pipe2d budget (µm²) | Pipe8 budget (µm²) | Registered vs pipe8 (µm²) |
| ---: | ---: | ---: | ---: |
| 600 | 43,647.61 | 58,975.73 | 1,130.25 spare |
| 624 | 41,968.86 | 56,707.43 | 1,138.05 over |
| 630 | 41,569.15 | 56,167.36 | 1,678.12 over |
| 640 | 40,919.64 | 55,289.75 | 2,555.73 over |
| 650 | 40,290.10 | 54,439.13 | 3,406.34 over |
| 680 | 38,512.60 | 52,037.41 | 5,808.07 over |

### Folded cells and fewer relays

The [folded cells](../cell_shrink/folded.json) save 7,467.16 µm² across
736 arithmetic gates and 232 relays. Removing the pads saves another
1,451.39 µm². The [split capture bank](../readout/reg_tile.py) adds
four clock buffers (30.03 µm²) to the original 324 HD cells. The table
charges **5,044.84 µm² once per tile** for that bank. Only the first
row has a full tile placement. Its split projection adds 14 HD rows.
The last column gives the launch period needed to match occupied-cell
density against pipe2d and pipe8, respectively.

| 2×2 design | Cells (µm²) | Rows (µm²) | Die (µm²) | Break-even periods (ps) |
| --- | ---: | ---: | ---: | ---: |
| [Folded, held inputs](folded_def.json) | 43,912.12 | 69,426.59 | 81,796.00 | 596.39 / 805.82 |
| Folded plus split bank, projected | 48,956.95 | 79,551.30 | 92,686.88 | 534.93 / 722.79 |
| [Rescheduled, held inputs](../factor_graph/evidence/foldedtile.json) | 40,198.55 | — | — | 651.48 / 880.27 |
| Rescheduled plus split bank, projected | 45,243.39 | — | — | 578.84 / 782.11 |

The [folded dot](../compact_route/folded/dot4_folded.json) passed
[distributed RC](../folded_rc/evidence/routed_tt680.json) and
[flat Magic capacitance](../rc_crosscheck/tt680/folded_flat.json)
at 680 ps with a common guarded read at 1,960 ps. At 640 ps the
[flat extraction](../rc_crosscheck/TIMING.md#folded-arithmetic)
failed reset on pair 92 and missed timing pulses. The distributed
640 ps result alone cannot qualify this design.

The [rescheduled dot](../factor_graph/candidates.json) uses 25 relays
instead of 58. Across four dots this saves 2,972.85 µm² on relays
and 740.71 µm² on timing distribution. The [seed DEF](folded_def.json)
shows why fewer cells need not mean a smaller die. Occupied area drops
from 10,978.03 to 10,049.64 µm² per dot while row area grows from
17,476.76 to 17,716.99 µm². The held-input 2×2 test passed at 680 ps
with nominal loads and a 1,790 ps read. Neither split projection has
demonstrated that period on a wired, registered tile.

If the rescheduled tile retained 680 ps with its split bank, it would
have 6,794.02 µm² to spare against pipe8 and still exceed pipe2d's
budget by 6,730.79 µm². Removing all remaining relays would recover only
2,252.16 µm². The [shared full adder](../shared_arith/shared.json) uses
the same 31 sites as the folded majority and parity pair. Matching
pipe2d requires further reductions in arithmetic, interface or timing
cost, or a shorter launch period.

## Reproduce

From `wave-physical`, run the offline checks. The comparisons exit silently
when the inventories match.

```sh
python3 -B surfing/area/compact.py
cmp surfing/area/compact.json build/surfing/area/compact.json
python3 -B surfing/area/dense.py
cmp surfing/area/dense.json build/surfing/area/dense.json
python3 -B surfing/area/interface.py
python3 -B surfing/area/local.py | cmp surfing/area/local.json -
python3 -B surfing/area/powered.py | cmp surfing/area/powered.json -
python3 -B surfing/area/folded.py | cmp surfing/area/folded.json -
python3 -B -m unittest discover -s surfing/area
```

With [`SKY130HD`](../../route/README.md) set, pass `--check-hd` to
`interface.py` to verify the latch area against the HD LEF and TT Liberty.
To recount sites, use the pinned HD platform and the local routed builds
of both pipelines, both held tiles, the tight, pad-free and packed dots
and the registered designs. The folded recount reads `cut2_folded` and
`factor_folded_seed` under `build/surfing/compact_route`. These commands read the existing layouts
without launching physical jobs.

```sh
python3 -B surfing/area/def_counts.py | cmp surfing/area/pipeline_def.json -
python3 -B surfing/area/def_counts.py --registered-placement | cmp surfing/area/registered_def.json -
python3 -B surfing/area/def_counts.py --check-routes
python3 -B surfing/area/folded.py --recount | cmp surfing/area/folded_def.json -
```
