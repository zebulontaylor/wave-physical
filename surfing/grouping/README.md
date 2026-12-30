# Place pulse drivers near their loads

For the smaller arithmetic graph with pruned trees, see
[compact pulse grouping](COMPACT.md). The comparisons below use the
regular arithmetic graph and a full tree on every tap.

On the 2×2 tile with a fixed backbone, moving cells, regrouping timing
loads and placing branch drivers near the pulse shapers reduced the largest
tap load from 68.83 to 11.55 fF. The branch outputs then drove longer
wires. The table shows the 95th percentile of extracted wire capacitance
in fF. Both comparisons use synthetic met2 pin patches and the same
189,591.83 µm² of cell area.

| Placement | Backbone | Tap | Branch | Active leaf | Data |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Free backbone](free.json), original | 22.56 | 19.66 | 28.46 | 39.31 | 20.61 |
| Free backbone, moved cells and reassigned leaves | 14.23 | 10.85 | 21.73 | 30.11 | 16.32 |
| [Fixed backbone](paired.json), original | 3.38 | 45.92 | 29.45 | 37.95 | 22.56 |
| Fixed backbone, moved cells, reassigned leaves and paired branches | 3.32 | 10.42 | 44.51 | 33.14 | 17.40 |

With the fixed backbone, the peak data load fell from 61.91 to 42.10 fF.
The mean rose from 5.62 to 5.86 fF as some shorter nets grew. On the free
backbone, the first buffer level improved from 49.75 to 25.63 fF at the
95th percentile while transmitter loads rose from 10.20 to 24.32 fF.

## Check pulse arrival and height

The [distributed pulse test](../tree/README.md) uses the routed SPEF,
schematic timing cells and 3 fF gate or 6 fF transmitter input loads.
Two launches 1 ns apart at TT, 1.8 V and 25 °C exercise the timing path.
Skew is the larger of the two arrival spreads across the 40 final assist
pins. All 40 passed in every case. The other columns count failures among
all 68 taps and 2,000 pins. A weak pulse peaks below 90% of supply.
A missing pulse never crosses half supply.

| Placement | Final skew (ps) | Weak taps | Weak pins | Pins missing pulses |
| --- | ---: | ---: | ---: | ---: |
| [Free backbone, original](../tree/grouped.json) | 414.78 | 0 | 0 | 0 |
| [Free backbone, regrouped](../tree/local.json) | 402.85 | 0 | 0 | 0 |
| [Fixed backbone, original](../tree/spines.json) | 52.64 | 2 | 40 | 32 |
| [Fixed backbone, regrouped and paired](../tree/local_spines.json) | 36.42 | 0 | 72 | 0 |

With the paired branches, all 64 transmitter launches and eight first-level
pins were weak. Substituting [layout-extracted timing cells](../tree/local_spines_layout.json)
on the same wires left 32 weak transmitter launches and the same eight
first-level pins. These measurements cover pulse distribution only.

## Estimate wire spans

Use the [wire flow](../wires/README.md) to build the `grouped` and `spines`
placements. From `wave-physical`, compare the placement estimates before
running the router.

```sh
python3 -B -m unittest discover -s surfing/grouping
python3 -B -m surfing.grouping.compare build/surfing/wires/grouped --localize
python3 -B -m surfing.grouping.compare build/surfing/wires/spines --localize --pair-taps
```

The [comparison](compare.py) reports half-perimeter wire length (HPWL) in
µm. A net's span is the width plus height of the rectangle enclosing its
pin centers. For a pin with several rectangles, the estimate uses the center
of the one with the widest short side. The routed wire can take another
access point, branch or detour.

For the [four-output transmitter placement](../wires/README.md#count-cells-before-routing),
run these commands after building `fanout_seed`. Compare `after.hpwl_um`
in the two reports to isolate the extra pass.

```sh
seed=build/surfing/wires/fanout_seed
python3 -B -m surfing.grouping.compare "$seed" --localize --pair-taps
python3 -B -m surfing.grouping.compare "$seed" --localize --pair-taps --shorten
```

In this placement, `--shorten` reduced the longest transmitter rail from
286.72 to 172.08 µm. The 95th percentile across all data rails fell from
134.59 to 121.29 µm. On the second logic level it rose from 94.18 to
99.64 µm. These spans exclude routing detours.

The [fanout reroute](fanout.json) used the shorter placement and the
drawn cell abstracts. Across the 512 transmitter rails, the 95th
percentile of wire capacitance was 34.38 fF and the maximum was 81.77 fF.
Only this placement was routed. The seed provides no capacitance baseline.
After routing `fanout`, compare its placement and extraction with
`fanout_seed` in the same shell.

```sh
python3 -B -m surfing.grouping.compare "$seed" build/surfing/wires/fanout \
  --localize --pair-taps --shorten
```

## What changes

* `--regroup` swaps timing loads between leaves of the same pulse shaper.
  The [assignment](group.py) minimizes a local cost that penalizes large
  spans and distant loads. It moves each sink and the far capacitor of its
  nominal π section together. Every leaf retains its fanout and padding.
  A transmitter still occupies two slots. The original and by-output
  mappings both keep each gate on its existing spine and level.
* `--localize` first moves cells into empty row sites. The [placer](place.py)
  visits the transmitters, the first two buffer levels, gates on data nets
  spanning more than 100 µm, and timing cells. It penalizes squared spans
  to reduce the longest wires, which can increase the total. Fixed cells
  and boundary pins stay in place.
* `--pair-taps` places both branch inverters side by side near their shaper.
  It penalizes tap spans above 45 µm more heavily and brings empty leaves
  back toward their parent driver. The branch wires to active leaves can
  grow as a result.
* `--shorten` adds up to five passes after local placement, starting with
  the longest data rails. The placer considers each distant load as well
  as the average target. A rail spanning 115 µm or more incurs an extra
  penalty of 40 times the squared excess, in addition to its original
  squared span. Shorter transmitter wires can leave gates on the next
  level driving longer wires. Compare the individual levels before using
  the result.

## Fit larger drivers and stretch pulses

`--placement-from` uses [`widen_tcl`](place.py) to fit wider masters on the
original rows. The first pass retains cell order and orientation and
minimizes squared changes in horizontal center position. Fixed anchors
take priority but can shift if a wider cell would overlap one. A row
that cannot fit its new widths stops the build.

`--stretch` adds two four-site inverters to the stop input of each selected
shaper. The placer packs both on the outer side of the shaper and faces
their outputs toward it. If the first pass displaced a spine, the placer
looks for a data gate it can move to a nearby row to free enough space
between the anchors. It then fits that row again. The delay inverters
inherit the shaper's fixed or movable status.

Both placement modes remove single-site gaps after moving cells because
the library has no filler that fits one site. The final pass holds anchors
at their assigned sites and keeps adjacent branch pairs together.

## Check the reroute

Use the same library, floorplan and SPICE configuration as the seed.
Choose fresh trial directories and run the physical jobs sequentially.

```sh
wires=build/surfing/wires
python3 -B surfing/wires/build.py --name local --by-output --wn .95 --wide \
  --regroup "$wires/grouped" --localize
python3 -B surfing/wires/build.py --name local_spines --by-output --wn .95 --wide \
  --regroup "$wires/spines" --localize --pair-taps
python3 -B -m surfing.grouping.compare "$wires/grouped" "$wires/local" --localize
python3 -B -m surfing.grouping.compare "$wires/spines" "$wires/local_spines" \
  --localize --pair-taps
```

With a trial directory, the comparison checks the new DEF coordinates,
pin mapping, fanout, area and route hashes before reporting wire
capacitance in fF. A build made with `--place-only` contributes placement
hashes and wire spans only. `level_0` covers every transmitter output, including
all four pairs driven by one launch in the [fanout topology](../../../wave-array/surfing/OPTIMIZED.md).
The three numbered levels plus `later_data` partition the `data` row.
On the regular tile, `leaf` covers the 280 leaves driving active loads,
and `pad_only` covers the other 264.
Each net includes full coupling to its neighbors, so the totals count
shared capacitors twice.
