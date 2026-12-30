# Spread cells before routing a congested graph

Use `--spread` to compare a second legalization of the same core.
It runs after the optional [RC optimizer](OPTIMIZER.md). Start in
`wave-physical`. These commands reproduce the larger core used for
the dot-product retry, without invoking OpenROAD.

```sh
d=surfing/compile_dot
q=build/surfing/compile_route/dot_spread_plan
python3 -B -m surfing.compile_route "$d/automatic.json" "$d/dot4_wave.hex" "$q" \
  --seed 38 --utilization 0.47826086956521746 --optimize --spread --inputs-only
python3 -B -m surfing.compile_route "$d/automatic.json" "$d/dot4_wave.hex" "$q" \
  --seed 38 --utilization 0.47826086956521746 --optimize --spread --check
cmp "$q/spread.json" surfing/compile_route/evidence/spread/dot4_38.json
```

Use `../wave-rv32/surfing/exec/graph.json` and
`../wave-rv32/surfing/physical/train.hex` with a fresh output for the
RV32 execution core. Use seed 37 and utilization 0.55 for the smaller
floorplan. These are the first two settings in the [retry ladder](recovery.py).

## Placement rule

[The spreading pass](spread.py) leaves the timing backbone, masters,
row grid and connectivity fixed. It blends each movable cell's original
position with its cumulative share of occupied sites and pin allowances
on each axis. It moves 45% toward the uniform distribution, reserves
at least two sites of padding per movable cell during legalization,
and fits the nearest free row interval. Two local sweeps reduce the
wire cost and penalize more than six terminals per routing square.
The final search can reuse the padding. It checks cell overlap, row
orientation, one-site gaps, boundary tracks and timing anchors again.

Each 6.9 µm square spans fifteen metal-2 pitches. For a net spanning
`nx` columns and `ny` rows, the demand per square is
`(nx + ny - 2) / (nx * ny)` over that net's bounding box. Local moves
and swaps add 0.35 per intersecting net and 0.5 per terminal to this
estimate. The search minimizes wire RC and the sum of the sixth powers
of those adjusted loads. Both terms have equal weight at the start.
This puts more weight on the most crowded squares. Three sweeps bound
the number of local trials.

`spread.json` records both placements' measurements. The final decision
uses the mean unadjusted demand over the busiest 5% of the routing grid.
The compiler keeps the original if demand fails to decrease, the padded
cells cannot fit, estimated wire length increases by more than 20%, or
estimated peak capacitance increases by more than 30%. These limits are
placement heuristics. Detailed routing and circuit simulation still
determine whether a candidate is usable.

## Same-area comparisons

Each row compares two placements of exactly the same cells at the same
core size. Values are pre-route estimates for the pulse core. Registered
HD banks are outside these measurements.

| Plan | Peak demand | Busiest 5% mean | Max boxes covering a square | Estimated length (mm) | Peak load (fF) |
|---|---:|---:|---:|---:|---:|
| [Dot, seed 38](evidence/spread/dot4_38.json) | 20.88 → 14.64 | 16.89 → 13.12 | 44 → 33 | 25.48 → 28.18 | 28.15 → 31.38 |
| [RV32, seed 37](evidence/spread/rv32_37.json) | 22.22 → 15.74 | 16.37 → 13.82 | 55 → 38 | 71.27 → 76.58 | 61.90 → 61.88 |
| [RV32, seed 38](evidence/spread/rv32_38.json) | 20.30 → 14.69 | 15.94 → 12.80 | 45 → 38 | 72.10 → 78.70 | 62.31 → 64.00 |

The [dot plan](evidence/spread/dot4_38_plan.json) and RV32 plans for
[seed 37](evidence/spread/rv32_37_plan.json) and
[seed 38](evidence/spread/rv32_38_plan.json) record areas, master counts
and placement hashes. The estimates distinguish reduced local congestion
from shorter total wire. All three trials reduced peak demand while
increasing total estimated length.
