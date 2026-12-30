# Compile a single-rail kernel from RTL

Give the [compiler](generic.py) a combinational SystemVerilog top and its
source files. It chooses where to sample the data, builds FAST and E trees
and checks the mapped logic against the RTL. Each output bit has a pulse
relay. The receiver samples the result at a fixed delay from each launch,
which can be longer than the interval between launches.

## Search from RTL

Run from `wave-physical` with the sibling `wave-eda` and `wave-array`
checkouts. Use Python 3.10+, NetworkX, SciPy, Yosys with `yosys-abc`
and OpenSTA (`sta`). Set `SKY130HD` to the [OpenROAD test library
directory](../../route/README.md) for the SKY130 HD TT Liberty file.

This example maps [four unsigned products and their sum](../../../wave-array/surfing/kernels/dot4.sv).
For another kernel, change the top and the files after `--rtl`.

```sh
mkdir -p build/surfing
w=$(mktemp -d "$PWD/build/surfing/generic.XXXXXXXX")
python3 -B -m surfing.single_rail.generic "$w/dot" \
    --top dot4 --rtl ../wave-array/surfing/kernels/dot4.sv
```

The [frontend](generic_frontend.py) flattens the selected top. Keep
registers, memories and launch control outside it. Use input and output
ports with defined binary values. The compiler rejects mappings that
need a tie cell at an output. The mapped gates must belong to the
supported [SKY130 HD cell set](map.py).

The search writes `$w/dot/search.json` and proves up to three mappings.
Read `$w/dot/candidate_0/interface.json` to connect the scalar ports of `mapped.v`.
Inputs and outputs each start at bit zero, in declaration order with
the least significant bit first within each port. For `dot4`, `i0`
through `i15` carry `a`, `i16` through `i31` carry `b` and `o0`
through `o9` carry `sum`. The router uses the physical module name
`dot4_sr` for every kernel. The interface records the original top.

## Read the shortlist

Inspect `search.json` for the candidate ranking and rejection reasons.
The search tries ABC mapping and, for suitable arithmetic, alternate
[compressor implementations](generic_arithmetic.py). The [cut search](generic_cutgen.py)
tries one, two and three pulse banks by default. A net shared by several
loads needs only one relay per crossed boundary. The [balancer](generic_balance.py)
can delay a short branch at one load. The [tree search](generic_tree.py)
can delay E at a relay whose data settles late.

The [cost model](generic_cost.py) estimates the launch period, cell area
and supply energy per launch. It uses TT timing, estimated wire loads,
measured relay delays and a [sample of switching activity](generic_hazards.py).
The ranking uses the midpoint of the static and sampled period estimates.
The search minimizes `period_ps² × area_um2 × energy_pj` by default.
Use `--banks` to set the bank counts to explore, `--beam` to limit the
number of parents that receive further edits and `--shortlist` to limit
the number of proved mappings.

The `shortlist` entries point to directories such as `candidate_0` with
`design.json`, `mapped.v` and `proof.json`. The [proof](generic_proof.py)
checks the bank boundaries and both control trees. It treats each relay
as a wire and proves equivalence to the RTL. For a compressor mapping,
it checks the weighted bit products and compressor identities, then
uses ABC to prove the remaining edits. With up to 20 input bits it
also checks every assignment against the RTL for these mappings.
Check `cec.log` for the ABC result.

## Route and test the pulse timing

Configure [OpenROAD](../../route/README.md) and use [ngspice with KLU
and the pinned transistor models](../reference/README.md). Run physical
jobs sequentially. Resume the proved search above with a budget of four
route attempts. To start from RTL in one command, append
`--routes 4 --qualify` to the first command.

```sh
python3 -B -m surfing.single_rail.generic "$w/dot" --resume --routes 4 --qualify
```

The [physical search](generic_physical.py) checks the routed pins,
placement, supplies, antenna violations and coupled SPEF. A retry or a
new layout based on the extracted timing consumes another route attempt.
Inspect `$w/dot/physical/physical.json` for the ranked routes. Each
successful attempt has a `route/summary.json` with cell and core areas.

The [tuner](generic_tune.py) fits the pulse schedule on eight training
words. Training also sets the read delay. If the eight fresh words expose
a timing failure, the tuner can use them to refine the schedule. It then
checks eight holdout words at a fixed schedule and read. The search
stops after the holdout check, even on failure. To test one exact launch
period, add `--target-ps` followed by the period in ps.

With at least five input bits the [vector generator](generic_vectors.py)
uses 24 distinct words. Smaller kernels reuse values across bursts.
Check `holdout_overlap_words` in the qualification summary for any
holdout inputs that appeared during training or repair.

In `search.json`, look for the selected route and read delay under
`winner`. If no candidate passes, the command exits with status 1.
Inspect `physical.rejected` for route errors and `qualification` for
the attempted schedules.

The [transient checker](generic_transient.py) uses the routed wiring at
TT, 1.8 V and 25 °C with 6 fF per output and at most 5 ps per step.
It checks every relay's local FAST and E pulses, data stability through
evaluation with a 30 ps guard on each side, the X pulse and reset.
Each output must stay within 10% of the expected rail for 20 ps on
both sides of the read. Inspect `errors` and `diagnostics` in the
burst's `results.json` for a failing pin and launch index. These tests
cover the sampled transitions at TT.

## Compare kernels

Run the [five kernels](../../../wave-array/surfing/kernels/README.md)
with one search policy and four route attempts per kernel. Use
`--tops dot4 mul8` for a subset.

```sh
python3 -B -m surfing.single_rail.generic_bench "$w/official" --routes 4 --qualify
```

In `$w/official/bench.json`, compare the static and routed estimates with the
measured period and read delay. The [benchmark driver](generic_bench.py)
checks the results against independent arithmetic references.

The [P30 comparison](RESULTS.md#routed-dot-at-tt) requires all 68 launches
to pass at **1,281 ps or less**, 5% above 1,220 ps. The benchmark freezes
the selected dot, schedule and read before replaying those seven bursts.
The `shared_words` field records inputs that also appear in the generic
bursts. The energy comparison uses the common occupied periods of the
12 fresh words. Supply energy includes the local FAST and E trees and
excludes input drivers, external pulse sources and receiver storage.
The [benchmark report](BENCHMARKS.md) gives the measured results and
the checks each kernel passed.

## Try a measured repair

Start from a routed search with a usable pair of training and fresh
traces in `qualify_0/fit*/`. The [repair pass](generic_repair.py) measures
each relay's setup and hold limits at the requested period. It can delay
a short data path or change E distribution to give a late path more time.
A dry run writes `repair.json` and, if it finds an improvement, a proved
mapping under `proposal/`. This example asks for 1,281 ps on the dot
search above.

```sh
python3 -B -m surfing.single_rail.generic_repair "$w/dot" "$w/dot_repair" \
    --target-ps 1281 --dry-run
python3 -B -m surfing.single_rail.generic_repair "$w/dot_repair" --resume
```

The dry run can succeed on a projected improvement that still misses the
target. The second command routes the proposal and fits the schedule at
the exact period. The layout can change pulse widths, loads and arrival
times. The routed run succeeds only after the pulse and fixed-read checks
pass. Both steps keep the original search available for comparison.

For the [benchmark repair](generic_repair_bench.py), start from the
`$w/official` directory above. This example uses only the dot product.

```sh
python3 -B -m surfing.single_rail.generic_repair_bench "$w/official" "$w/repair" \
    --tops dot4 --target-ps 1281
python3 -B -m surfing.single_rail.generic_repair_bench "$w/official" "$w/repair" \
    --tops dot4 --target-ps 1281 --resume --qualify
```

Read `$w/repair/bench.json` for the outcome and `$w/repair/dot4/repair.json`
for the edit and its projected timing. After the repaired dot passes the 24 generic
launches, the driver checks the P30 bursts at the frozen schedule and read.
The repair uses the calibration traces only. If the original search already
ran the holdout or P30 bursts, these checks replay the same inputs.

## Probe difficult transitions

For a routed kernel with at least six input bits, try the
[probe tuner](generic_probe_tune.py). This example takes the first
entry in `ranked` from the dot search's `physical/physical.json` and
writes a separate TT trial.

```sh
candidate=$(python3 -B -c 'import json, sys; print(json.load(open(sys.argv[1]))["ranked"][0])' \
    "$w/dot/physical/physical.json")
python3 -B -m surfing.single_rail.generic_probe_tune "$candidate" "$w/dot_probe" --target-ps 1281
```

The [probe model](generic_probe.py) uses routed loads to select four
input pairs likely to expose new timing extremes or glitches. The tuner
fits one schedule on eight training, eight fresh and eight probe words.
It sets a new read from training, then checks fresh, probe and eight
independent words at that read. The independent words come from outside
the entire model pool and all three ordinary bursts. The tuner stops on
the first verification failure.

In `$w/dot_probe`, inspect `selection.json` for the inputs, `frozen.json`
for the schedule hash and read, and `summary.json` for the outcome. Here `--target-ps`
sets a preferred period. The fitter can increase it to reserve another
30 ps on projected setup, hold and recovery checks. A passing 32-launch
check sets `passed`. Check `meets_target` separately for the requested
period. These measurements cover the tested transitions at TT.

To probe all five kernels, use the [benchmark driver](generic_probe_bench.py)
with the original run in `$w/official` and any repairs in `$w/repair`.
It selects the first ranked repair route when available and otherwise
uses the first ranked original route. Add `--plan-only` to print the
selections. The driver runs the P30 comparison only after the dot
passes the independent burst.

```sh
python3 -B -m surfing.single_rail.generic_probe_bench "$w" "$w/probe" --target-ps 1281
```

Read `$w/probe/bench.json` for the results. The [benchmark guide](BENCHMARKS.md#repeat-the-comparison)
shows how to repeat the full comparison and publish the evidence.

## Check the saved evidence and settled outputs

From `wave-lab`, run `make single-rail-generic-check` for the kernel,
compiler and CAE launcher tests and the offline evidence check.
With [CAE access](../../../wave-lab/README.md#run-vcs-on-cae), check
the five RTL tops on 10,000 launches each.

```sh
./scripts/cae.sh wave-generic
```

To test a proved mapping against its RTL and the independent reference,
pass one candidate directory per benchmark. From `wave-physical`, this
command tests the first mapping from the example search.

```sh
../wave-lab/scripts/cae.sh wave-generic "$w/dot/candidate_0"
```

Look for `PASS generic_tb top=dot4 mode=mapped launches=10000` in
the run's `summary.log` under `wave-array/build/vcs/`.
