# Size the arithmetic gates on the compact tile

Each plan keeps the launch registers and delay chains from its
[branch-delay proposal](../../../wave-eda/balance/pareto/plans) and
changes selected arithmetic cells from drive 1 to drive 2. A change
applies to the same gate in all four dot products. The search targets
the typical corner (TT). The routed screen checks all three corners.

| Plan | Capture cycles | Arithmetic cells resized | Target period (ps) | Routed TT period range (ps) |
| --- | ---: | ---: | ---: | --- |
| [kh4s](kh4s.json) | 4 | 100 | 1450 | [Empty, 1460 > 1397](../route/tile_k4b.json) |
| [kh3s](kh3s.json) | 3 | 104 | 1600 | [1564–1600](../route/tile_k3d.json) |
| [kj3s1475](kj3s1475.json) | 3 | 56 | 1475 | [Empty, 1496 > 1469](../route/tile_k3e.json) |

The ranges use the [nominal static checks](../route/README.md) at zero
phase. For `kh3s` the [consumer pulse check](../../../wave-eda/replay/pareto/results/tile_k3d_tt.json)
raises the lower bound to 1584 ps. [Gate simulations](../gate/results/pareto_k3d.json)
passed 10,000 words at each of 1591, 1592 and 1593 ps. Both the fast
and slow corners have empty three-cycle ranges at zero phase. See
the [tile comparison](../../../wave-lab/reports/pareto/README.md)
for variation and clock choices.

## Reproduce the plans

Work in `wave-physical` with NumPy and the [routing environment](../../route/README.md).
Start from the routed `tile_k3b` and `tile_k4` trials. The
[wave routing example](../route/README.md#route-a-wave-candidate)
takes their matching plans and capture indices 3 and 4. The commands
below run OpenSTA on temporary netlists and leave the routes unchanged.

```sh
src=../wave-eda/balance/pareto/plans
python3 -B pareto/sizing/extract.py tile_k3b tile_k4
dst=$(mktemp -d build/pareto/sizing/replay.XXXXXXXX)

python3 -B pareto/sizing/search.py tile_k4 --cycles 4 --period 1450 \
  --plan "$src/kh4-1450-250.json" --out "$dst/kh4s.json"
python3 -B pareto/sizing/search.py tile_k3b tile_k4 --calibrated --cycles 3 --period 1600 \
  --plan "$src/kh3-1600-320.json" --out "$dst/kh3s.json"
python3 -B pareto/sizing/search.py tile_k3b tile_k4 --calibrated --cycles 3 --period 1475 \
  --plan "$src/kj3-1475-270-270.json" --out "$dst/kj3s1475.json"
for name in kh4s kh3s kj3s1475; do
  cmp "pareto/sizing/$name.json" "$dst/$name.json"
done
python3 -B -m unittest discover -s pareto/sizing
```

[extract.py](extract.py) groups the 952 candidate gates into batches
with disjoint local neighborhoods. For each change it retains TT
rise and fall delay differences above 0.01 ps on the gate, its
drivers, their other loads and the gate's immediate loads. This
includes wire delays and clock-to-Q changes at shared launch flops.
The files in `build/pareto/sizing` identify the seed by its trial hash.

[search.py](search.py) updates the early and late extrema and the
[consumer pulse bound](../../../wave-eda/balance/mixed.py) for each
candidate. It greedily reduces a smooth maximum of setup, hold and
pulse errors, adding the local delay differences after each step.
The combined estimate reruns OpenSTA with all selected cells resized
at once. It prints two records per seed, before and after resizing.

The combined estimate retains the seed wire parasitics, clock tree
and receiver checks. Changing delay plans discards differences on
the original delay cell pins. The replacement branches use fixed
rise and fall delays. `--calibrated` adds a correction on the first
stage of each branch. A fresh route changes loads and slews. For
example, `kh4s` had estimated endpoint limits of 1461.35 and
1466.54 ps on the four-cycle seed. The routed upper bound fell to
1397 ps, below the 1460 ps lower bound.

## Export the 220-cell sizing model

Use `--spread` to reduce the maximum of per-receiver arrival spread
including both polarities and timing checks, and the consumer pulse
bound. The requested period and depth then affect the printed
diagnostics only. [model.py](model.py) applies the chosen drive
strengths together on each seed, removes the original delay stages
from the graph and exports TT arcs for the branch-delay optimizer.
The [two compressed graphs](../../../wave-eda/balance/pareto) are
planning inputs. Each retains the loads of its own routed seed.

```sh
python3 -B pareto/sizing/search.py tile_k3b tile_k4 --calibrated --spread \
  --cycles 3 --period 1400 --plan "$src/kj3-1475-270-270.json" --out "$dst/drive.json"
python3 -B pareto/sizing/model.py "$dst/drive.json" "$dst" tile_k3b tile_k4
for tag in tile_k3b tile_k4; do
  cmp "$dst/drive-$tag.json.gz" "$src/../drive-$tag.json.gz"
done
```
