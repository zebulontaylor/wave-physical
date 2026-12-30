# Compare the two pad-free capacitance extractions

The [coupled dot simulation](../padfree/evidence/routed_tt640.json) used
isolated cell extractions plus routed OpenRCX wires. The [flat Magic
extraction](../assembly/README.md#dots-without-capacitor-placeholders) of the
same 387 cells and routes gives **8.0% more incident capacitance** across
the 759 graph nets. The largest increase is 5.415 fF on pulse leaf
`p0_1_l0`. The flat view assigns less capacitance to the supplies and more
between signals. Scaling all wire capacitors by 1.08 would miss that change.

Use the composed deck to study distributed resistance and the flat deck
to study coupling across cell boundaries. Never add the entire SPEF to
the flat extraction. Both decks already include capacitance from the
routed metal. Neither comparison establishes a silicon timing margin.

## Count each contribution

The [comparison](compare.py) rebuilds the coupled 640 ps TT deck in
memory and verifies its hash, both transistor libraries and the flat
include against the saved evidence. It follows the 2,121 resistors to
assign each distributed capacitor terminal to its graph net. This
contraction is for accounting only. All 4,968 MOS cards match by
model, lengths, widths, four terminal nets, diffusion area and perimeter
after allowing source/drain exchange. These tables include only explicit
capacitors. The transistor models add voltage-dependent capacitance.

For a single net, incident C is the sum of all capacitors attached to it,
as if every other voltage stayed fixed. A signal-to-signal capacitor
contributes once to each endpoint. The table sums incident C across
the 754 loaded signals and five unconnected outputs. It excludes the
ten external 6 fF Q loads. There are no padding capacitors or stubs.

| Terminal at the other end | Isolated cells (fF) | OpenRCX wires (fF) | Composed (fF) | Flat Magic (fF) |
| --- | ---: | ---: | ---: | ---: |
| Ground or VSS | 530.10 | 2,449.04 | 2,979.15 | 982.08 |
| VDD | 463.14 | 0 | 463.14 | 1,096.63 |
| Another graph signal, both ends counted | 701.29 | 2,652.43 | 3,353.73 | 5,057.10 |
| Internal transistor node, graph end only | 757.82 | 0 | 757.82 | 1,024.30 |
| **Total incident C** | **2,452.36** | **5,101.48** | **7,553.83** | **8,160.12** |

OpenRCX uses abstract cells and reports ground-referenced wire C and
pairwise coupling without pin capacitance. One SPEF capacitor appears
on both incident nets. The [translator](../extracted/network.py) checks
both records and emits one explicit device. Its 6,892 coupling devices
total 1,326.22 fF once, 2,652.43 fF across the endpoints. The reset net
retains the [skipped segment](../padfree/README.md) at `xrx4/clear`.

Magic sees the generated transistor geometry, joined supply strips,
signal landings, wires and neighbours together. Its extraction omits
distributed wire resistance. The [flat export](../assembly/padfree_export.json)
includes a `1.29284p` capacitor between VDD and VSS. That is 1,292.84 fF
of supply capacitance and contributes zero to the signal table.
Summing every explicit device once, including rail-to-rail and internal
capacitors, gives 7,836.52 fF composed and 7,944.56 fF flat.

The composed deck couples 6,599 distinct pairs of graph signals. Of
these, 1,449 have contributions from both cell and wire models. A shared
pair can have several physically distinct coupling regions. Pair names
alone cannot identify any duplicated pin metal. The flat view couples
14,180 pairs, including 7,617 pairs absent from the composed deck.
Those extra pairs contribute 282.98 fF once. Extraction rules, shielding,
pin overlap and the neighbourhood seen by an isolated cell can all
affect the partition. The comparison cannot isolate their individual
effects. During a transition each coupling current depends on the
change in voltage difference between its terminals.

## Pulse network differences

The flat sum is higher on 728 of 754 loaded nets, including all 98
clock ladder, tap, branch and leaf nets. The clock input is separate.
These are mean incident loads per net with the largest absolute
difference in each group.

| Network | Nets | Composed (fF) | Flat (fF) | Largest increase (fF) |
| --- | ---: | ---: | ---: | ---: |
| Ladder | 27 | 4.28 | 4.93 | `b0_neg5` +1.21 |
| Tap | 12 | 4.89 | 5.53 | `b0_11` +0.84 |
| Branch | 16 | 14.20 | 15.19 | `p0_0_b1` +1.98 |
| Leaf | 43 | 29.98 | 32.36 | `p0_1_l0` +5.41 |

The five largest timing differences all occur on leaves of tap 1.
On `p0_1_l0`, capacitance to the supplies falls from 16.94 to 11.51 fF.
Coupling to other graph signals rises from 14.72 to 24.47 fF and
coupling to internal nodes rises from 3.36 to 4.45 fF. The result is
35.01 fF composed and 40.43 fF flat. Its largest coupling partner,
`t147`, actually falls from 1.45 to 1.24 fF. The total increase is
spread across other neighbours.

## Which forecast is closer?

For each [wire forecast](../pre_rc/README.md), add the same isolated
cell capacitances and compare with each extraction separately. The
calibrated coefficients come from `dot4_inset`. All numbers below
are mean absolute differences in fF. The flat comparison includes any
difference in how the cell itself was extracted.

| Wire forecast | Composed, all loaded | Flat, all loaded | Composed, 43 leaves | Flat, 43 leaves |
| --- | ---: | ---: | ---: | ---: |
| Schematic | 5.28 | 6.03 | 9.60 | 11.94 |
| Raw placement | 1.68 | 2.37 | 2.72 | 4.84 |
| Fitted placement | 1.17 | 1.49 | 3.19 | 5.29 |
| Raw guide | 1.52 | 2.12 | 2.94 | 5.07 |
| Fitted guide | 1.17 | 1.59 | 3.59 | 5.73 |

The two fitted estimates differ by only 0.002 fF in mean absolute
error against the composed deck. Fitted placement is closer to the
flat total per net. For timing leaves alone, raw placement is closer
to both. Use the [per-net comparison](results.json) to inspect the
heaviest branches before relying on the overall mean.

## Check the same cells at higher density

The [134 µm core](../pack_rows/README.md) provides a second comparison.
Its [coupled deck](../pack_rows/evidence/tt640.json) and
[flat assembly](../assembly/pack134_export.json) again match on all
4,968 transistors. [Incident C](pack134.json) goes from 7.770 pF composed
to 8.446 pF flat, up 8.7%. All 98 timing nets are higher in the flat
view. The largest difference is +5.00 fF on `p0_1_l7`. The fitted guide
is closest on average to both extractions at this density, with mean
absolute differences of 1.30 fF composed and 1.87 fF flat.

Both extractions show the imbalance on pair 139. The false rail
`n139` measures 39.65 fF composed and 39.46 fF flat, while `t139`
measures 14.34 and 16.42 fF. The placement estimate puts the two wires
within 0.28 fF of each other. The guide flags an extra 12.57 fF on
the false rail. OpenRCX measures a wire difference of 25.96 fF before
cell loads. The guide reveals the detour but understates its effect.

The [three transient runs](TIMING.md) all catch the failed reset on
this pair, even with correct stored results. Replacing the composed
capacitances with flat Magic moves the start of the common read window
75 ps later. Removing wire resistance alone leaves that window unchanged.

## Estimate sensitivity before routing

The [folded route](folded.json) keeps the same 759 graph nets while
changing arithmetic cells, pin locations, placement and routing.
Incident graph C rises from 8.178 pF composed to 8.957 pF flat (+9.5%).
Every timing branch rises. Its [two transients](TIMING.md#folded-arithmetic)
give different verdicts at 640 ps.

The [screen](screen.py) fits one multiplier per wire family on the two
Tight routes above. For each family, subtract total isolated-cell incident
C from flat incident C and divide by total OpenRCX wire C. Multiply the
estimated wire C by this factor. Keep cell parasitics, Q loads and wire
resistances unchanged. This treats the extraction difference as an
equivalent wire load for placement. It cannot reconstruct coupling to
specific neighbours.

| Wire family | Factor | Extra high load at placement (fF) | Extra high load with guides (fF) |
| --- | ---: | ---: | ---: |
| Arithmetic | 1.131 | 3.02 | 2.45 |
| TX | 1.111 | 2.86 | 2.67 |
| Timing leaves | 1.128 | 10.40 | 11.61 |
| Ladders, taps and upstream branches | 1.170 | 2.80 | 3.49 |
| D, Q, clock and clear | 1.010 | 8.33 | 4.64 |

For a high-load trial, add the family's 95th percentile residual after
scaling. The [held-out test](screen.json) uses the 754 loaded folded
nets and their own isolated cells. The guide input is the repaired
`imported.guide` used for detailed routing.

| Wire source | Original MAE to flat (fF) | Scaled MAE (fF) | Nets above high estimate | Largest excess (fF) |
| --- | ---: | ---: | ---: | ---: |
| Placement | 2.013 | 1.474 | 54 | 26.00 on `n92` |
| Global guides | 1.992 | 1.504 | 76 | 6.44 on `n92` |
| Routed OpenRCX | 1.046 | 0.426 | 71 | 1.24 on `d9` |

The largest remaining misses identify the actual reset failure on `n92`
and the weak assist on `p0_2_l1`. The latter exceeds the guide-based
high estimate by 4.13 fF. A per-net percentile cannot guarantee a
whole-dot margin. Check both sides of an imbalanced pair independently
and inspect long guides before choosing a placement. Applying the same
multiplier everywhere can hide relative timing errors.

## Reproduce

From `wave-physical`, run the offline checks with Python 3.10+.

```sh
python3 -B -m unittest discover -s surfing/rc_crosscheck
```

With the [pad-free route](../padfree/README.md#repeat-the-comparison) and
[exported flat include](../assembly/README.md#dots-without-capacitor-placeholders)
in the default build directories, compare individual nets or reproduce
the complete summary. No simulation is needed. The final command is
silent when the saved report matches.

```sh
python3 -B surfing/rc_crosscheck/compare.py --net p0_1_l0 --net p0_2_l1
set -o pipefail
python3 -B surfing/rc_crosscheck/compare.py | cmp - surfing/rc_crosscheck/results.json
```

With the packed route and its [flat export](../assembly/README.md#dots-without-capacitor-placeholders),
repeat the comparison on the smaller core.

```sh
python3 -B surfing/rc_crosscheck/compare.py --packed | cmp - surfing/rc_crosscheck/pack134.json
```

With all three builds present, verify the folded comparison and fit.

```sh
python3 -B surfing/rc_crosscheck/compare.py --folded | cmp - surfing/rc_crosscheck/folded.json
python3 -B surfing/rc_crosscheck/screen.py | cmp - surfing/rc_crosscheck/screen.json
```

Pass a placement directory to use the saved coefficients without reading
its extraction. The result keeps the [pre-route schema](../pre_rc/README.md).
Use `--stage guide` to add the global guide and `--guide-file imported.guide`
when the route uses a repaired guide. Omit `--high` for the scaled estimate.

```sh
python3 -B surfing/rc_crosscheck/screen.py build/surfing/compact_route/dot4_folded --high
```
