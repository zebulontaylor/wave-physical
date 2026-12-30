# Place and route a lowered pulse graph

Use the [lowering pass](../../../wave-eda/surfing/lower) to build a leveled
graph from registered SystemVerilog. A vector file supplies packed input and
expected output words in hex. Start in `wave-eda` with Yosys available.

```sh
python3 -B -m surfing.lower.examples
python3 -B -m surfing.lower surfing/lower/add8.json surfing/lower/add8.sv
python3 -B -m surfing.lower frontend/small_hd.json ../wave-array/rtl/small_hd.sv
```

From `wave-physical`, prepare the physical inputs in a fresh directory.
This step needs Python and a C++17 `g++`. It writes the connected SPICE
source, generated cell views, placement and routing commands. Run
`--check` to regenerate these files in a temporary directory and compare
them byte for byte. Neither command starts OpenROAD.

```sh
d=../wave-eda/build/surf_lower
top=small_hd_wave
out=build/surfing/compile_route
python3 -B -m surfing.compile_route "$d/$top.json" "$d/$top.hex" "$out/${top}_plan" --inputs-only
python3 -B -m surfing.compile_route "$d/$top.json" "$d/$top.hex" "$out/${top}_plan" --check
cmp "$out/${top}_plan/preflight.json" "surfing/compile_route/evidence/base/$top.json"
python3 -B -m unittest discover -s surfing/compile_route
```

For a routed result, set the [OpenROAD environment](../../route/README.md)
including an absolute `SKY130HD`. The [launcher](EXECUTE.md) takes
`build/route.lock` and records the queue and solver times.
Use the same commands with `top=add8_wave` for the adder.

```sh
python3 -B -m surfing.compile_route "$d/$top.json" "$d/$top.hex" "$out/$top"
python3 -B -m surfing.compile_route "$d/$top.json" "$d/$top.hex" "$out/$top" --check
python3 -B -m surfing.compile "$d/$top.json" "$d/$top.hex" --route "$out/$top" --out "$out/${top}_tt"
```

The last command runs the [electrical checks](../compile/check.py).
`--check` always takes the original graph, vectors and placement options.
Use `--check-hardware` with new vectors to recheck the archived route
and bind the new stimulus to the same SPEF. The lowered graph must match
byte for byte. Arithmetic defaults to Folded. To select Weak or Tight,
pass `--weak` or `--tight` throughout, including both checks and the
SPICE run. The [cross-library selector](../compile_energy/ROUTED.md)
checks each extraction against its own cell geometry and compares matched
training runs before testing the selected profile.

```sh
python3 -B -m surfing.compile_route "$d/$top.json" "$d/${top}_holdout.hex" "$out/$top" --check-hardware
python3 -B -m surfing.compile "$d/$top.json" "$d/${top}_holdout.hex" --route "$out/$top" --out "$out/${top}_holdout"
```

This last invocation measures a new read window. For a held-out test
at the original read delay, use the [training and route search](SEARCH.md)
and resume only its selected training run. The search can compare new
routes or reuse routed layouts without starting OpenROAD.

## Choose placement and recovery options

The baseline limits cell area to 55% of available row sites and uses
seed 37. The compiler chooses the smallest whole-micrometer square that
fits the target, timing chains and power grid. `--utilization` sets
the occupancy ceiling. `--seed` controls deterministic placement search.
`--optimize` compares the result with an [RC placement](OPTIMIZER.md) of
the same graph. It writes estimated costs and the selected candidate to
`plan.json`. Add `--spread` to [reduce local congestion](SPREAD.md) at
the same core area. It reports the tradeoff with estimated wire length
and peak load in `spread.json`. Use [`--partition`](PARTITION.md) to group
cells by shared operands while limiting peak capacitance and resistance
in each wire class. With a matching routed placement, `--wire-control PATH`
can move the endpoints of nets with large measured detours.

`--guides` enables [guide repair](GUIDES.md)
between global and detailed routing. To target capacitive detours on
an existing baseline, use `--guide-control PATH` instead of `--guides`.
This mode requires one attempt with exactly the same placement as the
reference route.

```sh
python3 -B -m surfing.compile_route "$d/$top.json" "$d/$top.hex" "$out/${top}_search" \
  --utilization .55 --seed 37 --optimize --guides --attempts 3
```

The default runs one attempt. With a larger budget the compiler retries
only if placement runs out of legal space or the router reports a
[recognized physical failure](execute.py). It stops on invalid inputs,
timeouts, missing models or audit failures. Each retry adds 15% of the
original site budget and increments the seed. The lock and solver limits
apply to each attempt. Set `--lock-timeout` and `--timeout` in seconds
to override their 3,600 and 1,800 second defaults. Use `--stagnation 8`
to stop a route after eight completed passes with identical unresolved
markers. This option is off by default because a later pass can still
clear those markers.

`attempts.json` records the recipes, failure reasons and artifact hashes.
Each failed directory remains under `attempts/`. The first complete result
appears at the output root. `--check` verifies the failed attempts and
rebuilds the selected plan. The [adder recovery example](evidence/add8_recovery.json)
deliberately requests a full core, exhausts the free intervals and obtains
a legal second placement. It stops before routing.

```sh
python3 -B -m surfing.compile_route "$d/add8_wave.json" "$d/add8_wave.hex" "$out/retry/add8_wave" \
  --utilization 1 --attempts 3 --inputs-only
cmp "$out/retry/add8_wave/attempts.json" surfing/compile_route/evidence/add8_recovery.json
```

## What the placement checks

[The deck](../compile/emit.py) fixes all arithmetic gates, transmitter and
receiver pairs, shapers, ladder sizes and timing loads. [The route builder](route.py)
checks the port order, rail polarities, input pulse levels and acyclic
connectivity. It verifies each active LEF macro against the generated
library. The default uses Folded arithmetic and Narrow support cells with
no proxy padding capacitors.

[The placer](place.py) reserves one strip per timing chain and places each
inverter pair, shaper and active branch drivers on the same row. It orders
data cells by the positions of adjacent producers and consumers, allocates
height by occupied sites and fits the nearest legal row intervals. A
fixed-seed [wire-length search](../compact_route/squeeze.cpp) shortens
the rails. The final pass removes one-site gaps, assigns ports to metal-2
and metal-3 tracks and checks row orientation, bounds and overlaps. The
same rules apply to every graph. No earlier placement is required.

For Python integrations, [`prepare`](route.py) takes a fresh output
directory, the graph and vector paths, and an optional [`Recipe`](planner.py).
It returns the stimulus design and a legal placement. `place.read(folder)`
loads a saved plan from its hash-checked placement commands without
executing Tcl. `planner.evaluate(layout)` checks legality and reports
the RC estimate. Supply `optimizer(layout, *, score, seed)` and
`scorer(layout)` as keyword arguments to `prepare` or `run` to compare
another placement pass. The optimizer edits a copy and returns JSON
diagnostics. It may move ordinary cells and ports. The planner rejects
changes to wiring, masters, rows and timing anchors. A finite nonnegative
`cost` from the scorer decides which legal candidate to keep. Ties keep
the baseline.

## Placement measurements

Each linked `preflight.json` records the area by master family, loaded and
unused signals, before and after pin spans and file hashes. Cell area
includes the timing chain and I/O. Row area counts whole legal core sites
at 0.46 × 5.44 µm. The square die includes a 10 µm margin on each side.
The span is the largest data net half-perimeter before routing. It does
not include detours, vias or coupling.

| Graph | Levels | Chains | Cells | Cell area (µm²) | Row area (µm²) | Die side (µm) | Peak span (µm) |
|---|---:|---:|---:|---:|---:|---:|---:|
| [Small HD](evidence/base/small_hd_wave.json) | 3 | 1 | 100 | 2,712.60 | 5,074.87 | 92 | 33.20 |
| [Adder](evidence/base/add8_wave.json) | 8 | 1 | 238 | 5,512.79 | 10,044.63 | 123 | 41.52 |
| [Parity](evidence/base/parity_wave.json) | 6 | 2 | 230 | 5,955.71 | 10,840.40 | 125 | 34.96 |
| [Dot](evidence/base/dot4_wave.json) | 21 | 2 | 1,291 | 30,294.05 | 55,092.84 | 256 | 44.38 |
| [Optimized small HD](evidence/opt/small_hd_wave.json) | 2 | 1 | 82 | 2,322.23 | 4,354.18 | 87 | 26.86 |
| [Optimized adder](evidence/opt/add8_wave.json) | 8 | 1 | 189 | 4,286.61 | 7,807.49 | 110 | 38.14 |
| [Optimized parity](evidence/opt/parity_wave.json) | 4 | 2 | 183 | 4,767.07 | 8,678.32 | 114 | 56.40 |
| [Optimized dot](evidence/opt/dot4_wave.json) | 13 | 1 | 651 | 16,783.60 | 30,589.34 | 196 | 43.46 |

To reproduce the optimized rows, add `--optimize` to `surfing.lower`
and use `"$d/opt/$top.json"` with the original vectors. The optimized
parity graph occupies fewer sites but has a longer peak span. These area
and span results alone do not establish routability or timing.

The [routed comparison](SEARCH.md#measured-route-comparison) covers the
100-cell Hamming circuit and 238-cell adder. Each of their four layouts
has a [route audit](evidence/routes), [assembled mask checks](../assembly/compiled)
and [coupled circuit measurements](../compile/evidence).

## Find the failing stage

* A graph, master, or row error exits before `preflight.json`. The error
  identifies the offending net, instance, pin or row. The early metal-2
  check rejects any cell shape within 325 nm of a supply rail.
* For physical jobs, `execution.json` reports the failed phase, queue
  time and available routing metrics. After placement, `clearance.json`
  lists actual metal-2 power-grid conflicts. For pin access or route failures, inspect `openroad.log`
  and the detailed router's `drc*.rpt` files in the route directory.
* `results.json` requires a complete route with zero router violations
  and an extracted path to every sink. `audit.json` additionally checks
  the DEF against the planned poses and binds the coupled SPEF to the
  SPICE terminals. Rerun `--check` to verify both against the inputs.
* Electrical failures appear separately in the simulation directory's
  `results.json`. A route audit alone does not certify the pulse train.
