# Group timing loads on the compact tile

The [compact placement](../compact_route/README.md) keeps one pulse
chain per dot product. Each timing tap serves one logic level. The
[regrouping pass](compact.py) changes which nearby gates share a leaf
inverter while retaining each gate's original tap. It works on the
four-chain tile and the single-chain dot product.

## Compare the placement steps

The [path report](compact_paths.json) separates two changes on the same
51,809.69 µm² of inset cells. First the [data placer](../compact_route/squeeze.py)
moves transmitters, gates and leaf drivers to shorten the data rails.
It can leave a branch driving distant loads. The timing pass then moves
154 leaf drivers and 80 padding loads and reassigns 674 timing pins.
Data cells, branch drivers, pulse shapers and the ladder stay in place.

The table shows the 95th percentile of pin spans in µm. Each span is
the width plus height of the pin bounding box.

| Inset placement | Transmitter rail | Tap | Branch | Leaf |
| --- | ---: | ---: | ---: | ---: |
| Original | 106.10 | 12.76 | 128.08 | 163.82 |
| After data placement | 75.75 | 12.76 | 195.38 | 141.86 |
| After timing grouping | 75.75 | 12.76 | 84.28 | 107.66 |

## Follow the same timing pins

On the earlier [short-cell route](../compact_route/cut2_short.json),
the [480 ps test](../compact_rc/evidence/rc.json) found weak pulses on
eight timing pins. The path report follows those same aliases through
the inset placement, even if a different adder has the longest wires.

| Pin | Leaf span before grouping (µm) | After (µm) | Parent branch before (µm) | After (µm) |
| --- | ---: | ---: | ---: | ---: |
| `f347` | 81.60 | 43.72 | 86.74 | 75.52 |
| `f595`, `f596` | 96.64 | 61.20 | 125.62 | 81.50 |
| `f562`, `f563` | 69.40 | 72.36 | 136.90 | 13.58 |

The carry and parity pins `f595` and `f596` now share leaf `p1_2_l0`.
Its parent drives four leaf inverters. Their previous branch,
`p1_2_b1`, drives two leaf inverters and a 25.4064 fF padding load.
That branch now serves `f562` and `f563`. The padding stays connected
to the same net throughout. Wire capacitance alone excludes both the
padding load and transistor input capacitance.

## How grouping works

1. Partition each tap's loads along the long axis of the pin bounding
   box. Try both initial axes and both positions for a partial group.
   Swap individual loads to shorten the resulting groups. Launch and
   gate pins stay separate because one launch occupies two slots.
2. For a tap with two live branches, compare the ways to divide whole
   full groups between the branches. Keep the partial group on its
   original leaf. A missing leaf contributes 25 µm of nominal met4 to
   the [padding model](../tree/tree.py). The placement cost represents
   that 3.70 fF as 16 µm of branch span.
3. Move leaf drivers and padding on the site grid. The cost penalizes
   the squared branch and leaf spans, with extra weight above 80 and
   85 µm respectively. The branch term includes the padding allowance.
   A short distance to the branch driver breaks ties when a sibling
   sets the outer edge of the branch bounding box.

`timing(deck, layout)` updates the placement and its graph in memory and
returns the revised deck. `reapply(deck, graph)` replays the same wiring
for another stimulus period. Both use the original load aliases and
move each resistor destination with its far capacitor. A change in
fanout, tap membership or data connectivity fails the replay.

## Reproduce the comparison

From `wave-physical`, build the [compact routes](../compact_route/README.md)
for `cut2_short` and `cut2_inset`. The comparison uses a C++17 compiler
to rerun data placement. Generate a fresh preview with the first command
if its directory does not already exist.

```sh
python3 -B surfing/compact_route/refine.py preview_paired3 --source cut2_inset --inputs-only
base=build/surfing/compact_route
python3 -B -m surfing.grouping.paths "$base/cut2_inset" "$base/preview_paired3" \
  --geometry-only --reference "$base/cut2_short"
python3 -B -m unittest discover -s surfing/grouping
```

The [comparison](paths.py) checks the regenerated SPICE and placement
commands against the trial. The preview records wire estimates for
the two inset placements. To measure the routed wires, use a completed
trial as the second path and omit `--geometry-only`. Each routed stage
records its own wire capacitance and driver-to-pin resistance. The
inverters separate these loads, so adding them cannot predict pulse
height or delay. Use a [transistor test](../compact_rc/README.md) for
that check.
