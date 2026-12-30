# Group shared operands and repair measured wire detours

Use `--partition` to compare placements at the same area after any
[RC optimization](OPTIMIZER.md) and [spreading](SPREAD.md). Start in
`wave-physical` with fresh output directories. This example uses a
[dot with duplicated launch rails](../compile_tx2/README.md). Both
commands stop before OpenROAD.

```sh
d=surfing/compile_route/evidence/partition
p=build/surfing/compile_route/dot_partition
python3 -B -m surfing.compile_route "$d/dot4_wave.json" surfing/compile_dot/dot4_wave.hex "$p" \
  --optimize --partition --seed 37 --inputs-only
python3 -B -m surfing.compile_route "$d/dot4_wave.json" surfing/compile_dot/dot4_wave.hex "$p" \
  --optimize --partition --seed 37 --check
cmp "$d/dot.json" "$p/partition.json"
cmp "$d/dot_plan.json" "$p/preflight.json"
```

The [planner](partition.py) weights data connections, shared input bits
and pulse distribution links. It recursively splits movable cells into
groups of up to 24. Each split balances cell widths against the weight
of links across the cut. Two sweeps visit the busiest groups first and
try legal moves and swaps near connected pins and group centers.
Rows, timing anchors, ports, pulse assignments and cell masters stay
fixed. The search rejects moves that raise peak estimated capacitance or
peak resistance in any wire class. It selects the proposal only when
both peak routing demand and the mean over the busiest 5% of the grid
decrease. Check `selected` in `partition.json` before using `after`.

## Use measured loads

If a routed design has heavy detours, repeat the original placement
options and add `--wire-control ROUTE`. Use one attempt because the
measurements belong to one placement. The planner verifies the route
hashes, placement, net terminals and SPEF loads. It writes a
`wire_control.json` snapshot for replay without the route directory.
The next command uses the saved snapshot for the 1,864-cell RV32 block.
Set an absolute `SKY130HD` as described in the
[routing setup](../../route/README.md).

```sh
d=surfing/compile_route/evidence/partition
p=build/surfing/compile_io/rv32_wire_plan
python3 -B -m surfing.compile_io.route ../wave-rv32/surfing/exec/graph.json \
  ../wave-rv32/surfing/physical/train.hex "$p" --optimize --seed 38 \
  --utilization 0.47826086956521746 --wire-control "$d/rv32.json" --inputs-only
cmp "$d/rv32.json" "$p/wire_control.json"
cmp "$d/rv32_plan.json" "$p/preflight.json"
```

For each data, branch or leaf wire, the planner compares extracted
capacitance with its estimate and the peak estimate of its class. A
wire qualifies if its load exceeds both the class peak and 1.35 times
its estimate. Two sweeps target cells on those wires. For each candidate
the planner sums the products of the original extracted capacitance
and the new estimated capacitance over the qualifying wires. It requires
this score to decrease and permits up to 5% more peak and top-5% mean
demand. The per-class capacitance and resistance limits still apply.

## Pre-route comparisons

Each row compares the same core before and after one placement pass.
The [tile and carry-increment RV32 recipes](../compile_io/ROUTING.md)
include spreading. Add `--partition` to the carry-increment command
to reproduce the [smaller RV32 plan](evidence/partition/increment_plan.json).
The estimates exclude the HD
banks added around the tile and RV32 cores. The cut counts nets
crossing the busiest horizontal line.

| Core and pass | Peak demand | Busiest 5% mean | Cut | Wire length (mm) | Peak branch (fF) | Peak leaf (fF) |
|---|---:|---:|---:|---:|---:|---:|
| [Dot, partition](evidence/partition/dot.json) | 19.59 → 18.52 | 16.97 → 15.81 | 139 → 144 | 20.98 → 21.79 | 14.09 → 12.79 | 22.54 → 22.54 |
| [Tile, partition](../compile_io/evidence/tiled/partition.json) | 26.23 → 25.55 | 21.88 → 21.67 | 559 → 552 | 142.35 → 142.59 | 35.82 → 34.06 | 47.32 → 46.55 |
| [Smaller RV32, partition](evidence/partition/increment.json) | 17.88 → 17.11 | 15.48 → 15.29 | 200 → 203 | 63.09 → 63.12 | 24.63 → 24.63 | 35.65 → 35.39 |
| [RV32, measured loads](evidence/partition/rv32.json) | 20.30 → 20.30 | 15.94 → 15.97 | 231 → 231 | 72.10 → 72.81 | 41.59 → 41.59 | 34.73 → 33.76 |

On the original RV32 the score fell from 29,300 to 27,082 fF². Of 55 qualifying
wires, 36 estimates fell, six rose and 13 stayed equal at 0.001 fF
precision. The original extraction measured 52.05 fF on `t940`, over
five times its 9.46 fF estimate. The new estimate is 2.55 fF. On
`p2_10_l2`, the original extraction measured 92.87 fF and the estimate
fell from 24.52 to 22.59 fF. New routes and coupled transients are
necessary to establish actual loads and pulse integrity.
