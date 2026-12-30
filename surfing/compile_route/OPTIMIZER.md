# Improve a legal placement before routing

Use `--optimize` on [the physical compiler](README.md) to compare two
placements of the same circuit. The [planner](planner.py) checks that
timing anchors, cells, wiring, ports and row geometry match the baseline.
It uses the candidate only if it lowers the full [RC score](../compile_rc/model.py).
The placement pass never reads the design name, test vectors or simulation
outcomes. The separate `surfing.lower --optimize` option changes the logic
graph before placement.

## Search and constraints

[The optimizer](optimizer.py) orders movable cells by the most expensive
net each one touches, breaking ties with a seeded shuffle. It averages
neighbor pin positions with weights proportional to estimated net cost
per sink. Around that target and the current location it tries a mirror,
up to four empty intervals and up to three exchange partners. Both
horizontal orientations are legal on each row. Adjacent cells of unequal
width exchange places inside their combined span. Other exchanges fit each
cell into the space vacated by the other. Every move leaves gaps of zero
or at least two sites for the available filler cells.

The search runs up to three sweeps. For each trial it recomputes the
incident nets, affected rail pairs and touched routing bins. A move must
decrease the electrical score and stay below or at the previous sweep's
maximum data rail capacitance, data path wire resistance, pair imbalance
and pulse leaf capacitance. The capacitances cover estimated signal
wiring. The model excludes gate input and intrinsic transistor loads.

To discourage crowding, the pass spreads each estimated tree length
over its pin rectangle, expanded by half a row on every edge. It adds up
the micrometers of wire in each 10.88 µm square and penalizes the sum of
their squares. The initial penalty equals 10% of the initial electrical
score. `details.demand_after.hot_bins` in `plan.json` lists the five
largest length estimates and lower-left bin coordinates in nanometers.
Reassigning boundary ports after the sweeps must reduce the full
electrical score. `--check` rebuilds the placement and compares its files.

## Scoring large sweeps

When a sweep visits at least 512 cells, the [placer](optimizer.py) sends
each cell's legal moves and swaps to a [C++ scorer](sweep.cpp) as one
batch. The scorer keeps the netlist and bin loads between batches and
updates only the affected nets and bins. It uses the same pin order,
tree tie breaks and load limits as the Python model. Python checks the
winning score before committing each move. A mismatch stops placement.
Smaller sweeps use Python directly. [Spreading](SPREAD.md) and
[partitioning](PARTITION.md) use the same mechanism.

From `wave-physical`, run `python3 -B -m unittest surfing.compile_route.test_score_batches`
to compare all scores and rejections on a small graph. To time a larger
registered placement, set [`SKY130HD`](../../route/README.md) and use
a fresh output directory. Both comparisons below must be byte-identical.

```sh
d=surfing/compile_io/evidence/increment
archive=surfing/compile_route/evidence/partition
out=build/surfing/compile_route/increment_partition
time python3 -B -m surfing.compile_io.route "$d/rv32_surf_operation.json" \
  "$d/training.hex" "$out" --optimize --spread --partition --seed 37 --inputs-only
cmp "$out/preflight.json" "$archive/increment_plan.json"
cmp "$out/partition.json" "$archive/increment.json"
```

## Placement estimates

Each row compares the same graph before and after the placement pass,
with the default 55% row utilization ceiling and seed 37. Positive
percentages are reductions. Pair imbalance sums the absolute difference
in wire capacitance across all true and false output pairs. The final
three rows apply the unchanged search to larger graphs.

| Graph | Cells | RC cost | Tree length | Pair imbalance | Peak rail load | Peak pulse leaf load |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Small HD](evidence/optimizer/base/small_hd_wave.json) | 100 | 5.5% | 2.7% | 14.2% | 17.7% | 24.0% |
| [Adder](evidence/optimizer/base/add8_wave.json) | 238 | 8.8% | 5.2% | 23.9% | 7.8% | 19.7% |
| [Parity](evidence/optimizer/base/parity_wave.json) | 230 | 6.6% | 5.2% | 14.4% | 0.0% | 16.6% |
| [Dot](evidence/optimizer/base/dot4_wave.json) | 1,291 | 4.7% | 2.7% | 16.4% | 0.0% | 6.9% |
| [Optimized logic, Small HD](evidence/optimizer/opt/small_hd_wave.json) | 82 | 9.8% | 6.6% | 4.5% | 0.0% | 12.2% |
| [Optimized logic, Adder](evidence/optimizer/opt/add8_wave.json) | 189 | 5.6% | 3.9% | 15.2% | 0.0% | 8.5% |
| [Optimized logic, Parity](evidence/optimizer/opt/parity_wave.json) | 183 | 19.3% | 13.4% | 14.1% | 28.9% | 7.4% |
| [Optimized logic, Dot](evidence/optimizer/opt/dot4_wave.json) | 651 | 3.9% | 2.3% | 18.0% | 0.0% | 8.0% |
| [32-bit adder](evidence/optimizer/scale/add32_wave.json) | 1,614 | 5.2% | 3.3% | 15.2% | 1.3% | 10.4% |
| [32-bit variable shift](evidence/optimizer/scale/sll_wave.json) | 1,310 | 5.5% | 3.8% | 20.7% | 0.3% | 1.1% |
| [2 × 2 dot array](evidence/optimizer/scale/tiled_wave.json) | 2,616 | 5.2% | 3.5% | 7.2% | 0.0% | 13.7% |

These are pre-route estimates. The density penalty omits layer capacity,
pin obstructions and vias. A better score alone establishes neither the
routed length nor the pulse margin. Inspect the [route audit](README.md)
and run the electrical checks on the newly extracted circuit.

## Reproduce a placement

Follow the [compiler setup](README.md) for the graph and vectors. From
`wave-physical`, use a fresh output directory. The following commands
produce the adder's first placement comparison and check the selected
placement without starting OpenROAD.

```sh
d=../wave-eda/build/surf_lower
out=build/surfing/compile_route/add8_rc
python3 -B -m surfing.compile_route "$d/add8_wave.json" "$d/add8_wave.hex" "$out" --optimize --inputs-only
python3 -B -m surfing.compile_route "$d/add8_wave.json" "$d/add8_wave.hex" "$out" --optimize --check
cmp "$out/plan.json" surfing/compile_route/evidence/optimizer/base/add8_wave.json
python3 -B -m unittest -v surfing.compile_route.test_optimizer
```

For the optimized logic rows, lower with `--optimize`, use the graph
in `$d/opt` with the same vector file, and compare to `evidence/optimizer/opt`.
For the larger inputs, generate the graphs and three short vector files
from `wave-eda`. The vectors exercise the compiler interface and have
no role in placement scoring.

```sh
d=build/surf_lower/scale/opt
python3 -B -m surfing.lower --optimize surfing/lower/add32.json surfing/lower/add32.sv --out "$d"
python3 -B -m surfing.lower --optimize frontend/sll.json ../wave-rv32/rtl/sll.sv --out "$d"
python3 -B -m surfing.lower --optimize frontend/tiled.json ../wave-array/rtl/dot4.sv ../wave-array/rtl/tiled.sv --out "$d"
printf '%s\n' '0 0' 'ffffffffffffffff 1fffffffe' '1ffffffff 100000000' > "$d/add32_wave.hex"
printf '%s\n' '0 0' '100000005 a' '1fffffffff 80000000' > "$d/sll_wave.hex"
printf '%s\n' '0 0' '100000001 1' 'ffffffffffffffff e1384e1384' > "$d/tiled_wave.hex"
```

From `wave-physical`, use `d=../wave-eda/build/surf_lower/scale/opt`
in the adder example, replace `add8_wave` with the chosen graph name
and compare to `evidence/optimizer/scale`.
