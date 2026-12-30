# Estimate wire loads before detailed routing

Use a [compiler placement](../compile_route/README.md) to score cell
moves and identify heavy rails, unequal pairs and pulse branches. A
second estimate uses global guides to find detours. Neither prediction
reads a detailed route or SPEF.

From `wave-physical`, choose a directory containing a completed
`--inputs-only` plan. The first command gives just the placement score.
The second lists three witnesses per risk. Drop `--summary` to retain every
net and sink.

```sh
plan=build/surfing/compile_route/small_hd_wave_plan
python3 -B -m surfing.compile_rc "$plan" --score
python3 -B -m surfing.compile_rc "$plan" --summary --limit 3
```

After global routing, add `--guide route.guide`. For a repaired route,
choose `--guide imported.guide` so the estimate follows the guides that
reached detailed routing. Only `--compare` opens the completed extraction,
after prediction. It requires the same net and sink inventories.

```sh
route=build/surfing/compile_route/small_hd_wave
python3 -B -m surfing.compile_rc "$route" --summary --guide route.guide --compare
```

## Read the estimates

| Result | Meaning |
| --- | --- |
| `rc[net].cap_ff` | Wire capacitance including the full incident coupling at this endpoint. Excludes device, cell and external loads. |
| `ground_ff`, `coupling_ff` | Estimated shares of the same capacitance. They sum to `cap_ff`. |
| `hpwl_um`, `length_um` | Pin box half-perimeter and estimated tree length in µm. |
| `parallel_demand` | Average other same-layer wire demand in the bins crossed by this net, in equivalent tracks. |
| `sink_r[pin]` | Estimated resistance in Ω from the driver to that particular pin. |
| `sink_rc_ps[pin]` | Path R times the entire net C divided by 1,000, in ps. A load screen that puts all wire C at that sink. |
| `limits` | Ranked witnesses for data and timing load, sharing, coupling, length, RC, guide detour and rail imbalance. |
| `summary.cost` | Placement objective. Smaller values favor shorter wires, smaller load outliers and better paired loads. |

`detour_um` counts guide length beyond the placement tree. A longer
tree on a branched net can be legitimate. Inspect the proposed route
before calling any particular path avoidable. Ranking flags select the
top `--limit` entries. The `high_load` flag triggers at the family scale
below. None of these flags replaces a transistor pulse or hold check.
See the [two extractions of one dot](../rc_crosscheck/TIMING.md) for a
case where all stored words were correct but an intermediate pulse was
too weak.

## Score a placement

```python
from surfing.compile_route.place import read
from surfing.compile_rc import Scorer, net_cost, pair_cost, predict_layout, score

layout = read("build/surfing/compile_route/small_hd_wave_plan")
cost = score(layout)["cost"]
cache = Scorer(layout)
t, n = next(iter(cache.groups["pairs"].items()))
a, b = cache.row(t), cache.row(n)
contribution = net_cost(a) + net_cost(b) + pair_cost(a, b)
report = predict_layout(layout)
```

`Scorer` caches connectivity and reads live cell and port coordinates.
Recompute only the incident nets and their pair terms after a move.
Rebuild the cache if connectivity changes. Unloaded outputs have no
wire estimate. The [compiler optimizer](../compile_route/optimizer.py)
uses this interface and handles congestion and legality separately.

For a net with estimated C in fF, maximum sink R in Ω and family scale
S in fF, [the objective](model.py) adds `C × (1 + C/S + R/1000)`.
Each complementary output pair adds the absolute difference of its two
capacitances once. Scales around the 90th percentile of the original
fit route are 10 fF for TX, 11 for data, 3 for taps and ladders, 20 for
branches and leaves, 28 for the root clock, 21 for inputs and clear,
and 7 for stored outputs. Those scales control the weight on outliers.
Compare scores for alternative placements of the same netlist. A change
in design size also changes the number of terms.

## Model and limits

The [placement reader](../compile_route/place.py) validates the compiler
manifest, LEF and placement commands. Earlier builds without manifests
use `placed.def`. Coordinates are in nm after applying the cell orientation.
Two-pin routes use Manhattan distance. Three pins meet at the coordinate
median. Larger nets use a rectilinear minimum spanning tree rooted at
the driver, with quadratic work in the fanout. The [wire and guide
coefficients](../pre_rc/README.md) come from `dot4_inset`. A guide trace
adds layer changes and excess grid steps to the exact pin spans.

The [coupling estimate](risk.py) splits each driver-to-sink path equally
between its two L bends and normalizes demand to the estimated tree
length. Each horizontal or vertical bin covers 6.9 µm. With guide edges
it uses the actual grid pitch and occupied layers. Wires shorter than a
guide step use the pin approximation. For each net, sum other wires'
parallel demand in each traversed bin and average by length. The
[fit](fit.py) regresses observed coupling fraction against
`log(1 + parallel_demand)`, weighting by measured cap on the single
reference design. Separate models cover data, TX, timing and boundary
wires. A shared bin does not identify an adjacent conductor or its
switching direction. Do not add the two ends' full incident coupling
when counting individual physical capacitors. Use extracted mutual
capacitors for coupled simulation.

## Coverage and comparisons

The [placement results](placed.json) pair the original and optimized
lowering for each of four designs at the same baseline placement recipe.
The larger [32-bit adder](../../../wave-eda/surfing/lower/add32.sv) uses
the optimized graph. All five designs are outside the fit. In parity,
lowering reduces total estimated C while increasing the peak data load.

| Graph | Loaded nets | Sink paths | Total wire C (fF) | Peak data C (fF) | Peak leaf C (fF) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Small HD | 177 → 147 | 272 → 229 | 571 → 508 | 7.29 → 5.91 | 16.37 → 15.97 |
| Adder | 410 → 318 | 666 → 501 | 1,570 → 1,078 | 9.21 → 8.34 | 24.57 → 16.65 |
| Parity | 412 → 338 | 563 → 458 | 1,517 → 1,300 | 7.64 → 12.38 | 24.91 → 19.61 |
| Dot | 2,253 → 1,177 | 4,007 → 2,333 | 12,299 → 5,943 | 9.88 → 9.66 | 36.51 → 31.74 |
| Adder, 32 bits | 2,899 | 4,579 | 16,452 | 10.02 | 46.34 |

The [routed controls](reference.json) are independent existing physical
designs. The table gives mean absolute error to OpenRCX, first at
placement then after global guides. The last column counts the actual
20 highest-coupling nets present in the predicted top 20. In the folded
dot the guide still overestimates one path by 100 Ω. Check the largest
errors in the JSON before trusting an individual estimate.

| Route | Original schematic C error (fF) | Wire C error (fF) | Sink R error (Ω) | Coupling C error (fF) | Coupling hits |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pad-free dot | 5.28 | 1.17 → 1.17 | 6.47 → 5.08 | 0.99 → 0.92 | 14 → 13 |
| 134 µm dot | 5.51 | 1.37 → 1.30 | 6.22 → 5.12 | 1.11 → 0.97 | 13 → 15 |
| Folded dot | 5.60 | 1.33 → 1.33 | 6.68 → 5.78 | 1.02 → 0.93 | 15 → 13 |
| TX2 tile | 6.31 | 1.53 → 1.43 | 7.40 → 5.03 | 1.19 → 1.02 | 12 → 14 |

The [compiler routes](compiled.json) use the original graph for each
design in control, placement, guides and combined order. Small HD control
wire C error falls from 2.03 fF for the schematic to 0.91 fF at placement
and 0.60 fF with guides. For the adder it falls from 2.31 to 0.87 and
0.85 fF. The schematic baseline counts missing wire loads as zero. The
guide estimate misses 11.19 fF on `p0_2_l1` in the adder with guide
repairs and overstates sink `xtx12:d` by 62.23 Ω in the control.

## Reproduce

Run the offline tests from `wave-physical`. No routing or simulation is
needed. The [audit](audit.py) takes directories in report order. With
the earlier routes built, the comparisons below are silent on a match.

```sh
python3 -B -m unittest discover -s surfing/compile_rc
set -o pipefail
python3 -B -m surfing.compile_rc.audit --routed \
    build/surfing/compile_route/{small_hd_wave,add8_wave}{,_place,_guides,_both} \
    | cmp - surfing/compile_rc/compiled.json
python3 -B -m surfing.compile_rc.fit build/surfing/compact_route/dot4_inset \
    | cmp - surfing/compile_rc/sharing.json
python3 -B -m surfing.compile_rc.audit --routed \
    build/surfing/compact_route/{dot4_padfree,dot4_pack134,dot4_folded,cut2_tx2} \
    | cmp - surfing/compile_rc/reference.json
```

To reproduce all nine plans, first generate the original and optimized
graphs and hex vectors in [the lowering flow](../../../wave-eda/surfing/lower).
From `wave-physical`, use the following commands with Bash or Zsh.
The extra adder uses [six independent sums](add32_wave.hex).

```sh
plans=$(mktemp -d)
d=../wave-eda/build/surf_lower
for top in small_hd_wave add8_wave parity_wave dot4_wave; do
    for version in base opt; do
        src=$d
        if [ "$version" = opt ]; then src=$d/opt; fi
        python3 -B -m surfing.compile_route "$src/$top.json" "$d/$top.hex" \
            "$plans/$top-$version" --inputs-only
    done
done
(cd ../wave-eda && python3 -B -m surfing.lower surfing/lower/add32.json \
    surfing/lower/add32.sv --optimize --out "$plans")
python3 -B -m surfing.compile_route "$plans/add32_wave.json" \
    surfing/compile_rc/add32_wave.hex "$plans/add32_wave" --inputs-only
python3 -B -m surfing.compile_rc.audit \
    "$plans"/{small_hd_wave,add8_wave,parity_wave,dot4_wave}-{base,opt} \
    "$plans/add32_wave" | cmp - surfing/compile_rc/placed.json
```
