# Fit the generated dot on fewer rows

The 134 µm floorplan fits the [pad-free dot](../padfree/README.md)
on **27.07% less row area**. Its die shrinks by **24.95%** with a 10 µm
border on each side. The original compact route passes a six-word
burst at 700 ps spacing. It fails the reset check at the control's
640 ps spacing.

| Floorplan | Rows × sites | Usable rows (µm²) | Occupied | Die edge (µm) | Die area (µm²) |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Pad-free control](../padfree/dot4_padfree.json) | 28 × 342 | 23,962.98 | 53.60% | 177.76 | 31,598.62 |
| [134 µm core](dot4_pack134.json) | 24 × 291 | 17,476.76 | 73.50% | 154.00 | 23,716.00 |

The 387 active cells occupy the same 12,844.82 µm² in both layouts.
The separate 362.85 µm² saving from removing 28 capacitor footprints
is already in the pad-free starting point.
The nominal core is a square. Count only whole 0.46 × 5.44 µm sites
inside it when calculating utilization. The first legal site starts
at (10.12, 10.88) µm. This boundary covers one dot with 32 held inputs,
ten receiver outputs and its pulse network. It excludes external
registers, clock generation and package I/O.

## Extracted wires

All routes connect 754 loaded nets to 1,529 sinks with zero router
violations. The netlist, SPICE source and LEF have identical hashes.
The total routed length changes by less than 1%,
but one detour increases the worst rail imbalance more than fourfold.

| Layout | Wire length (µm) | Peak TX (fF) | Peak internal data (fF) | Peak leaf (fF) | Largest rail difference (fF) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pad-free control | 26,553.30 | 13.81 | 16.86 | 31.75 | 6.04 |
| 134 µm core | 26,445.63 | 16.86 | 36.43 | 33.72 | 25.96 |
| [Same core, shorter guides](dot4_pack134_guide.json) | 26,389.37 | 15.14 | 32.24 | 32.88 | 22.15 |

The compact route takes `n139` to x = 10.35 µm on its way between
pins near x = 50–54 µm. Its extracted wire capacitance is 36.43 fF
including 21.70 fF of coupling. The complementary `t139` has 10.47 fF.
The table counts full coupling on each affected net, excluding devices.
The [router limitations](../wires/README.md) apply, including skipped
`LEF58_ENCLOSURE` rules without cut classes.

The [guide repair](../compact_repairs/README.md) shortens `t176`,
`t179` and `t255`. It cannot find enough free tracks to shorten
`n139` within its search area. The [comparison](repair_comparison.json)
shows that `n139` still spans 183.81 µm of routed segments for
a 45.60 µm pin span. Coupling falls to 16.28 fF as nearby wires move.
The same reroute increases the load on `n154` from 9.99 to 17.68 fF.

The [two-rail search](swap.py) tries each nearby rail that occupies
a saturated edge. It releases that rail's tracks, reroutes `n139`,
then finds a new path for the displaced rail. The change must save
at least four grid steps on the target and add at most two on the
other rail. The [selected pair](swap_exchange.json) shortens the `n139` guide from 25
steps to 12 while `n145` grows from seven to nine. The placement
and the other 752 guides stay fixed. The [detailed route](swap_diagnostic.json)
was stopped after pass 21. Passes 14–21 all reported three met2 short
markers between `p0_3_l0` and `t188`. This trial has no extracted
result.

The [assembled layout](../assembly/pack134.svg) passes the separate
[Magic and KLayout checks](../assembly/pack134.json) after the
[boundary joins](../assembly/README.md). All 4,968 transistors match
the intended circuit and 25,229 probes find no opens, shorts or
missing contacts.

## Check reset between launches

The [coupled transient](../padfree/run.py) uses layout-derived cell
models and the signal SPEF, with a 5 ps maximum timestep and inputs
offset by 70 ps. The pulse checks cover 306 data pairs at their drivers,
534 gate input pairs, ten receiver input pairs, 274 timing inputs and
twelve taps. The separate read checks expect 0, 900, 123, 552, 471 and
471 at three delays, 1,900, 1,920 and 1,940 ps after each launch.

At TT, 1.8 V and 25 °C, every data rail must fall below **0.18 V**
between pulses. All rows give the correct stored sums at all three
read delays. On the first compact route at 640 ps, `n139` reaches only
0.367 V. Both sinks fail, with the highest trough at `xg188:bf`.
The [shorter guides](../assembly/pack134_guide.json) leave the same
three reset failures despite passing both physical DRC checks.
The [extraction comparison](../rc_crosscheck/TIMING.md) also finds
the reset failure on the first route with flat Magic capacitances.
Its waveform shows the two rails during the fourth gap.

| Layout | Spacing (ps) | Common Q band (ps) | Worst trough (V) | TX lead (ps) | Product lead (ps) | Result |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| [Pad-free control](../padfree/evidence/routed_tt640.json) | 640 | 1,787.5–1,962.5 | 0.02446 | 120.675 | −5.532 | Pass |
| [134 µm](evidence/tt640.json) | 640 | 1,792.5–2,002.5 | 0.36949 | 137.337 | 28.819 | Fail |
| [134 µm](evidence/tt680.json) | 680 | 1,797.5–2,042.5 | 0.20651 | 101.328 | −4.296 | Fail |
| [134 µm](evidence/tt690.json) | 690 | 1,797.5–2,056.5 | 0.17976 | 92.237 | −12.825 | Pass |
| [134 µm](evidence/tt700.json) | 700 | 1,797.5–2,062.5 | 0.15669 | 83.094 | −21.523 | Pass |
| [134 µm](evidence/tt720.json) | 720 | 1,802.5–2,087.5 | 0.12920 | 64.781 | −39.248 | Pass |
| [Shorter guides](evidence/guide_tt640.json) | 640 | 1,797.5–2,002.5 | 0.42439 | 141.529 | 28.942 | Fail |

Each lead is the minimum time from the last new transmitter or partial
product rise to the first previous result at a receiver, measured at
half supply. At 700 ps, 56 to 64 new partial products rise before the
first old result on each handoff. All 64 rise before the last old
result. The 690 ps case clears the reset threshold by just 0.24 mV
at `xg188:bf`. These bursts do not establish an operating limit.

## Choose a floorplan

The [placer](place.py) translates the 40 fixed timing cells together by
an even number of rows to preserve their orientation. It scales each
movable cell's horizontal target around the core centre. It fits the
pulse drivers first and then the widest remaining cells. For each
candidate row, the [row packer](../grouping/place.py) minimizes squared
horizontal displacement for the given order. The selection cost adds
vertical displacement in the same units and penalizes rows above 0.38
signal pins per site. Single-site gaps cannot take a filler, so the
final pass closes or enlarges them. Each port stays on the same edge
and layer, aligned to a met2 or met3 routing track.

The [placement screen](preview.json) reports the longest pin spans
and the mean absolute capacitance difference between the true and
false rails of 306 pairs. The [wire model](../pre_rc/estimate.py)
uses horizontal and vertical pin distances. All five placements
use the same timing assignments and input drivers.

| Nominal core edge (µm) | Rows | TX span (µm) | Internal data span (µm) | Leaf span (µm) | Estimated pair difference (fF) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 157.76 | 28 | 45.30 | 56.88 | 106.18 | 0.648 |
| 136.00 | 24 | 46.68 | 52.74 | 98.36 | 0.650 |
| 134.00 | 24 | 46.68 | 52.74 | 97.44 | 0.634 |
| 131.44 | 24 | 44.98 | 52.28 | 96.06 | 0.659 |
| 130.56 | 23 | 58.84 | 60.06 | 106.28 | 0.669 |

The 134 µm option has the smallest estimated mean pair difference.
The 23-row placement stretches the longest transmitter rail by 30%
relative to the control. Several 42-site by four-row regions fill
completely on the compact layouts. Detailed routing and extraction
determine how that local density affects detours and coupling.

## Reproduce the comparison

From `wave-physical`, first build the [generated 480 nm dot](../compact_route/README.md#generate-the-cells-and-route-a-dot).
The following checks use its placement and extracted source hashes.
They run without starting OpenROAD.

```sh
routes=build/surfing/compact_route
python3 -B surfing/pack_rows/preview.py "$routes/dot4_tight"
python3 -B -m unittest discover -s surfing/pack_rows
```

With the [routing environment](../../route/README.md) and
[ngspice models](../README.md#reproduce), use a fresh trial directory.
The default nominal core width is 134,000 nm. Use `--edge-nm` for
another width and `--inputs-only` to stop before placement verification.

```sh
trial="$routes/dot4_pack134"
python3 -B surfing/pack_rows/route.py "$trial"
scratch=$(mktemp -d)
for period in 640 680 690 700 720
do
  python3 -B surfing/padfree/run.py "$scratch/tt$period" \
    --route "$trial" --period "$period" --read 1920
done
```

The route writes `audit.json` beside the placed DEF and extracted SPEF.
It checks the regenerated placement, cell masters,
power grid clearance, net connectivity and die dimensions. The
[burst checker](../padfree/run.py) writes `summary.json` in
each transient directory. The 640 and 680 ps commands exit 1 on
the expected reset failure. The three longer periods exit 0.

To try the shorter guides at the same placement, run in the same shell.
The last command reproduces the 640 ps failure and exits 1.

```sh
guided="$routes/dot4_pack134_guide"
python3 -B surfing/pack_rows/route.py "$guided" --repair-guides
python3 -B surfing/compact_repairs/compare.py "$trial" "$guided"
python3 -B surfing/padfree/run.py "$scratch/guide_tt640" --route "$guided" --period 640 --read 1920
```

For the two-rail search, select a routed compact dot with `--source`
and an interior data rail with `--target`. Use a fresh trial under
`build/surfing/compact_route` so the routing hook can find the
[guide search](../compact_repairs/guides.py). It starts from the
original global guides, checks the imported rectangles against the
plan and verifies track usage before detailed routing. Inspect
`exchange.json` for both guides and track usage.

```sh
paired="$routes/dot4_pack134_swap"
python3 -B surfing/pack_rows/swap.py "$paired" --source dot4_pack134 --target n139
```

Use `--inputs-only` to copy the verified source placement without
starting OpenROAD. On a completed guide import, replay just the
plan and capacity checks with
`python3 -B surfing/pack_rows/swap.py "$paired" --hook --verify`.

## Preview four dots

The [tile builder](../compact_route/repeat.py) mirrors four placed
dots around a shared clock. For a compacted dot, `crop_tile` trims
empty rows and columns while preserving the gaps between dots.
It keeps at least 25% of the sites free, checks the outermost cell
of each row for single-site gaps and translates every cell by the
same horizontal distance. Ports move with the new die boundary.

With `dot4_pack134` as the template, the 1,548 cells occupy
51,379.28 µm² on 48 rows of 580 sites each. That is 73.75% of
69,666.82 µm². The proposed die edge is 286.92 µm. This is a
placement estimate. Shared input and clock wiring requires its own
route, extraction and burst check.

```sh
python3 -B surfing/padfree/route.py "$routes/preview_pack134_tile" \
  --tile --source dot4_pack134 --inputs-only
```
